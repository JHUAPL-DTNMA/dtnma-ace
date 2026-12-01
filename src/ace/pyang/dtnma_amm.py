#
# Copyright (c) 2020-2026 The Johns Hopkins University Applied Physics
# Laboratory LLC.
#
# This file is part of the AMM CODEC Engine (ACE) under the
# DTN Management Architecture (DTNMA) reference implementaton set from APL.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#     http://www.apache.org/licenses/LICENSE-2.0
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
# Portions of this work were performed for the Jet Propulsion Laboratory,
# California Institute of Technology, sponsored by the United States Government
# under the prime contract 80NM0018D0004 between the Caltech and NASA under
# subcontract 1658085.
#
"""DTNMA-AMM Plugin
Copyright (c) 2023-2025 The Johns Hopkins University Applied Physics
Laboratory LLC.

This plugin implements the DTNMA Application Management Model (AMM) from
[I-D.ietf-dtn-adm-yang] as a collection of extensions and the module itself.
"""

import io
from dataclasses import dataclass, field
from typing import List, Tuple

from pyang import context, error, grammar, plugin, statements, syntax, util
from pyang.util import keyword_to_str

# Use ARI processing library when possible
try:
    from ace import ReferenceARI, ari_text
except ImportError:
    ari_text = None

MODULE_NAME = "ietf-amm"
""" Extension module name to hook onto """
MODULE_PREFIX = "amm"
""" Extension prefix """
INTERLEAVE = "$interleave"
""" pyang grammar rule marker for interleaved sub-statement groups """


class DtnmaAmmPlugin(plugin.PyangPlugin):
    """This plugin is just validation."""


def _choice_keywords(groups: List[Tuple]) -> List:
    """Flatten a $choice rule's keyword groups into unique keywords.

    :param groups: The keyword groups of a $choice rule.
    :return: The keywords in group order, without duplicates.
    """
    kws = []
    for grp in groups:
        for k in grp:
            if k not in kws:
                kws.append(k)
    return kws


def _rewrite_type_interleave(type_rules: List, amm_refines: List) -> None:
    """Replace the 'type' sub-statement $choice with an $interleave.

    The base YANG grammar gives 'type' a $choice of refinement keywords.
    A $choice is consumed by the first branch that matches a
    sub-statement, which would forbid the AMM + native refinement
    combinations that the amm:type interleave allowed.  Interleaving the
    AMM refinement keywords with the native ones preserves those
    combinations.

    :param type_rules: The 'type' statement rule list, rewritten in place.
    :param amm_refines: The AMM refinement sub-statements, kept first so
        the canonical order has them before the native ones, as used in
        converted modules (e.g. display-hint before length).
    """
    for i, rule in enumerate(type_rules):
        if isinstance(rule, tuple) and rule[0] == "$choice":
            type_rules[i] = (INTERLEAVE, amm_refines + _choice_keywords(rule[1]))


def _amm_type_validator(orig_check) -> callable:
    """Build a 'type' validator that relaxes BAD_RESTRICTION for AMM ident types.

    A native 'base' under 'type' is an IDENT refinement in the AMM
    mapping.  The base YANG grammar only allows the 'base' restriction
    on 'type identityref' and rejects it elsewhere with
    BAD_RESTRICTION, so drop that error when the type resolves to the
    AMM ident ARITYPE (directly or through a chain of TYPEDEF named
    types).

    :param orig_check: The original 'type' validator to wrap.
    :return: The AMM-aware 'type' validator.
    """

    def v_type_type(ctx: context.Context, stmt: statements.Statement):
        orig_check(ctx, stmt)
        if not _type_is_ident(ctx, stmt):
            return
        _drop_ident_base_restrictions(ctx, stmt)

    return v_type_type


def _drop_ident_base_restrictions(ctx: context.Context, stmt: statements.Statement) -> None:
    """Drop BAD_RESTRICTION errors for a type statement's native 'base' sub-statements."""
    bases = [(base.pos.ref, base.pos.line) for base in stmt.search("base")]
    ctx.errors = [err for err in ctx.errors if not (err[1] == "BAD_RESTRICTION" and (err[0].ref, err[0].line) in bases)]


def pyang_plugin_init():
    """Called by plugin framework to initialize this plugin."""
    plugin.register_plugin(DtnmaAmmPlugin())

    # Register that we handle extensions from the associated YANG module
    grammar.register_extension_module(MODULE_NAME)
    # ADM modules define value types as plain YANG typedefs (see the
    # native-typing design in draft-ietf-dtn-adm-yang). Allow an
    # amm:enum sub-statement inside a plain typedef body, mirroring the
    # placement allowed under amm:typedef objects, and allow the
    # semantic type statements (other than the native type, which the
    # YANG grammar already provides) under the plain typedef.
    # The native type is made optional: a TYPEDEF object may name its
    # semantic type with an AMM statement (e.g. amm:ulist) instead.
    _arg, _tdef_rules = grammar.stmt_map["typedef"]
    _tdef_rules[:] = grammar.spec_del_kwd("type", _tdef_rules)
    _tdef_rules.insert(0, ("type", "?"))
    # the TYPEDEF substatement table (draft-ietf-dtn-adm-yang) allows
    # if-feature; the base YANG grammar does not provide it under typedef
    _tdef_rules.insert(0, ("if-feature", "?"))
    grammar.add_to_stmts_rules(
        ["typedef"],
        [((MODULE_NAME, "enum"), "?")] + type_use("typedef", native_type=False),
    )
    # AMM refinement sub-statements under the native type statement
    # (migration: mirrors the refinements allowed under amm:type, minus
    # units, which the native type statement does not carry).  The AMM
    # keywords come first so the canonical order keeps them before the
    # native ones, as used in converted modules
    # (e.g. display-hint before length).
    _amm_refines = [
        ((MODULE_NAME, "display-hint"), "?"),
        ((MODULE_NAME, "int-labels"), "?"),
        ((MODULE_NAME, "cddl"), "?"),
        ((MODULE_NAME, "base"), "*"),
        # native base: an IDENT refinement on the type statement;
        # pyang's BAD_RESTRICTION for it is relaxed below
        ("base", "*"),
    ]
    _arg, _type_rules = grammar.stmt_map["type"]
    _rewrite_type_interleave(_type_rules, _amm_refines)
    # AMM extensions for the native identity statement (migration:
    # mirrors the amm:ident object substatements that have no native
    # YANG equivalent: the code point, the abstract marking, and the
    # formal parameters).  'base' stays a native keyword.
    grammar.add_to_stmts_rules(
        ["identity"],
        [
            ((MODULE_NAME, "enum"), "?"),
            ((MODULE_NAME, "abstract"), "?"),
            ((MODULE_NAME, "parameter"), "*"),
        ],
    )
    # Register the native identity as a children-carrying keyword so
    # the expand_1 phase recurses through it: AMM data keywords
    # (parameter, tblt, column, ...) nested under a converted identity
    # still need their i_children populated for the decoder.
    statements.add_keyword_with_children("identity")
    # Extension argument types
    syntax.add_arg_type("ARI", AriChecker())

    for ext in MODULE_EXTENSIONS:
        name = (MODULE_NAME, ext.keyword)
        grammar.add_stmt(name, (ext.typename, ext.subs))
        if ext.subs:
            statements.add_keyword_with_children(name)

    # ADM enumeration only at module level and optional
    # allowing for non-ADM YANG modules
    grammar.add_to_stmts_rules(
        ["module", "organization"],
        [((MODULE_NAME, "enum"), "?")],
    )

    # AMM object extensions with preferred canonicalization order
    grammar.add_to_stmts_rules(
        ["module", "submodule"],
        [(INTERLEAVE, [(name, "*") for name in AMM_OBJ_NAMES])],
    )
    # order of semantic type statements must be preserved because union and
    # dlist both depend on order
    for name in AMM_OBJ_NAMES + AMM_ORDERED_NAMES:
        grammar.data_def_stmts.append((name, "*"))

    # Allow these to be present in "grouping" and for "uses"
    grammar.add_to_stmts_rules(["grouping"], [(name, "*") for name in AMM_GROUPING_NAMES])
    for name in AMM_GROUPING_NAMES:
        statements.add_data_keyword(name)

    statements.add_validation_fun("grammar", ["namespace"], _stmt_check_namespace)
    statements.add_validation_fun("grammar", ["module"], _stmt_check_module_enums)
    statements.add_validation_fun("grammar", AMM_OBJ_NAMES, _stmt_check_obj_enum)
    statements.add_validation_fun("grammar", ["module", "submodule"], _stmt_check_module_objs)
    statements.add_validation_fun("grammar", [(MODULE_NAME, "int-labels")], _stmt_check_intlabels)
    statements.add_validation_fun(
        "grammar",
        # Statements with 'ARI' type above
        [
            (MODULE_NAME, "type"),
            (MODULE_NAME, "base"),
            (MODULE_NAME, "init-value"),
            (MODULE_NAME, "action"),
            (MODULE_NAME, "condition"),
            (MODULE_NAME, "period"),
            (MODULE_NAME, "start"),
            (MODULE_NAME, "min-interval"),
            (MODULE_NAME, "init-enabled"),
            (MODULE_NAME, "max-count"),
            (MODULE_NAME, "default"),
        ],
        _stmt_check_ari_import_use,
    )
    statements.add_validation_fun("unique_name", ["module"], _stmt_check_enum_unique)
    statements.add_validation_fun(
        "grammar",
        AMM_OBJ_NAMES
        + (
            (MODULE_NAME, "parameter"),
            (MODULE_NAME, "operand"),
            (MODULE_NAME, "result"),
        ),
        _stmt_check_documentation,
    )

    # A native 'base' under 'type' is an IDENT refinement in the AMM
    # mapping: wrap the base 'type' validator to drop the BAD_RESTRICTION
    # errors pyang raises for it (see _amm_type_validator).
    _orig_v_type_type = statements._validation_map.get(("type_2", "type"))
    if _orig_v_type_type is not None:
        statements._validation_map[("type_2", "type")] = _amm_type_validator(_orig_v_type_type)

    # Register special error codes
    error.add_error_code(
        "AMM_MODULE_NS_ARI",
        1,  # critical
        "An ADM module must have an ARI namespace , not %s",
    )
    error.add_error_code(
        "AMM_MODULE_NAME_NS",
        1,  # critical
        'The ADM module name "%s" does not agree with the module namespace "%s"',
    )
    error.add_error_code(
        "AMM_MODULE_OBJS",
        1,  # critical
        'An ADM module cannot contain a statement %r named "%s"',
    )
    error.add_error_code(
        "AMM_ORG_ENUM",
        4,  # warning
        'The ADM module "%s" must contain an organization with an amm:enum statement',
    )
    error.add_error_code(
        "AMM_MODEL_ENUM",
        4,  # warning
        'The ADM module "%s" must contain an amm:enum statement',
    )
    error.add_error_code(
        "AMM_OBJ_ENUM",
        4,  # warning
        'The ADM object %s named "%s" should contain an amm:enum statement',
    )
    error.add_error_code(
        "AMM_OBJ_ENUM_UNIQUE",
        1,  # critical
        "An amm:enum must be unique among all %s objects, has value %s",
    )
    error.add_error_code(
        "AMM_INTLABELS",
        1,  # critical
        "An amm:int-labels must have either 'enum' or 'bit' substatements in \"%s\"",
    )
    error.add_error_code(
        "AMM_INTLABELS_ENUM_VALUE",
        1,  # critical
        "An amm:int-labels 'enum' statement %r must have a unique 'value'",
    )
    error.add_error_code(
        "AMM_INTLABELS_BIT_VALUE",
        1,  # critical
        "An amm:int-labels 'bit' statement %r must have a unique 'position'",
    )
    error.add_error_code(
        "AMM_DOC_DESCRIPTION",
        4,  # warning
        'A description should be present under %s statement "%s"',
    )


@dataclass
class Ext:
    """Define an extension schema.

    :param keyword: Keyword name.
    :param occurrence: Occurrence flag
    :param typename: Argument type name (or None)
    :param subs: sub-statement keywords
    """

    keyword: str
    typename: str
    subs: List[Tuple[object]] = field(default_factory=list)


OBJ_SUBS_PRE = [
    ("if-feature", "?"),
    ((MODULE_NAME, "enum"), "?"),
    ("status", "?"),
    ("description", "?"),
    ("reference", "?"),
]
""" Substatements at the front of object definitions. """

AMM_OBJ_NAMES = (
    (MODULE_NAME, "typedef"),
    (MODULE_NAME, "ident"),
    (MODULE_NAME, "const"),
    (MODULE_NAME, "edd"),
    (MODULE_NAME, "var"),
    (MODULE_NAME, "ctrl"),
    (MODULE_NAME, "oper"),
    (MODULE_NAME, "sbr"),
    (MODULE_NAME, "tbr"),
)
""" AMM object types at the module/submodule level. """

AMM_ORDERED_NAMES = (
    # definition statements must preserve order
    (MODULE_NAME, "parameter"),
    (MODULE_NAME, "operand"),
    (MODULE_NAME, "result"),
    # semantic type statements
    (MODULE_NAME, "type"),
    (MODULE_NAME, "ulist"),
    (MODULE_NAME, "dlist"),
    (MODULE_NAME, "umap"),
    (MODULE_NAME, "tblt"),
    (MODULE_NAME, "column"),
    (MODULE_NAME, "union"),
    (MODULE_NAME, "seq"),
)
""" All data-like keywords to preserve order in canonical encoding. """

AMM_GROUPING_NAMES = tuple(AMM_ORDERED_NAMES)
""" Extensions allowed in "grouping" statements. """
AMM_USES_PARENTS = AMM_OBJ_NAMES + (
    (MODULE_NAME, "parameter"),
    (MODULE_NAME, "default"),
    (MODULE_NAME, "operand"),
    (MODULE_NAME, "result"),
)
""" Extensions containing "uses" statements. """

MODULE_STMT_ALLOW = (
    "_comment",
    "contact",
    "description",
    "extension",
    "feature",
    "grouping",
    "identity",
    "import",
    "include",
    "namespace",
    "organization",
    "prefix",
    "reference",
    "revision",
    "typedef",
    "yang-version",
    (MODULE_NAME, "enum"),
) + AMM_OBJ_NAMES
""" Allowed statements at the ADM module level. """


def type_use(parent: str, native_type: bool = True) -> List:
    """Get a list of type-use substatements for a particular parent.

    :param parent: The parent statement keyword.
    :param native_type: Include the native YANG type statement in the
        choice (omit it when the parent's grammar already provides it).
    :return: Choice of semantic type substatements.
    """
    opts = [
        [("uses", "1")],
        [((MODULE_NAME, "type"), "1")],
    ]
    if native_type:
        # native YANG type (migration: coexists with amm:type)
        opts.append([("type", "1")])
    opts += [
        [((MODULE_NAME, "ulist"), "1")],
        [((MODULE_NAME, "dlist"), "1")],
        [((MODULE_NAME, "umap"), "1")],
        [((MODULE_NAME, "tblt"), "1")],
        [((MODULE_NAME, "union"), "1")],
    ]
    if parent in ("dlist", "parameter", "operand"):
        opts.append([((MODULE_NAME, "seq"), "*")])
    return [
        ("$choice", opts),
    ]


# List of extension statements defined by the module
MODULE_EXTENSIONS = (
    # ARI enum assignment
    Ext("enum", "non-negative-integer"),
    # Type structure extensions
    Ext(
        "type",
        "ARI",
        subs=[
            (
                INTERLEAVE,
                [
                    ("units", "?"),
                    ((MODULE_NAME, "display-hint"), "?"),
                    ((MODULE_NAME, "int-labels"), "?"),
                    ("range", "?"),
                    ("pattern", "*"),
                    ("length", "?"),
                    ((MODULE_NAME, "cddl"), "?"),
                    ((MODULE_NAME, "base"), "*"),
                ],
            ),
            ("description", "?"),
            ("reference", "?"),
        ],
    ),
    Ext(
        "ulist",
        None,
        subs=(
            [
                ("description", "?"),
                ("reference", "?"),
                ("min-elements", "?"),
                ("max-elements", "?"),
            ]
            + type_use("ulist")
        ),
    ),
    Ext(
        "dlist",
        None,
        subs=[
            ("description", "?"),
            ("reference", "?"),
            (INTERLEAVE, type_use("dlist")),
        ],
    ),
    Ext(
        "seq",
        None,
        subs=(
            [
                ("description", "?"),
                ("reference", "?"),
                ("min-elements", "?"),
                ("max-elements", "?"),
            ]
            + type_use("seq")
        ),
    ),
    Ext(
        "umap",
        None,
        subs=[
            ("description", "?"),
            ("reference", "?"),
            ((MODULE_NAME, "keys"), "?"),
            ((MODULE_NAME, "values"), "?"),
        ],
    ),
    Ext(
        "keys",
        None,
        subs=(
            [
                ("description", "?"),
                ("reference", "?"),
            ]
            + type_use("keys")
        ),
    ),
    Ext(
        "values",
        None,
        subs=(
            [
                ("description", "?"),
                ("reference", "?"),
            ]
            + type_use("values")
        ),
    ),
    Ext(
        "tblt",
        None,
        subs=[
            ("description", "?"),
            ("reference", "?"),
            (
                INTERLEAVE,
                [
                    ("min-elements", "?"),
                    ("max-elements", "?"),
                    ((MODULE_NAME, "key"), "?"),
                    ((MODULE_NAME, "unique"), "*"),
                    ((MODULE_NAME, "column"), "*"),
                ],
            ),
        ],
    ),
    Ext(
        "column",
        "identifier",
        subs=(
            [
                ("if-feature", "?"),
                ("description", "?"),
                ("reference", "?"),
            ]
            + type_use("column")
        ),
    ),
    Ext("key", "string"),
    Ext("unique", "string"),
    Ext(
        "union",
        None,
        subs=[
            ("description", "?"),
            ("reference", "?"),
            (INTERLEAVE, type_use("union")),
        ],
    ),
    # Type narrowing extensions
    Ext("display-hint", "ARI"),
    Ext("cddl", "string"),
    Ext(
        "int-labels",
        None,
        subs=[
            ("enum", "*"),
            ("bit", "*"),
        ],
    ),
    Ext(
        "parameter",
        "identifier",
        subs=(
            [
                ("description", "?"),
                ("reference", "?"),
                ((MODULE_NAME, "default"), "?"),
            ]
            + type_use("parameter")
        ),
    ),
    Ext(
        "default",
        "ARI",
        subs=[
            ("description", "?"),
            ("reference", "?"),
        ],
    ),
    # managed objects
    Ext(
        "typedef",
        "identifier",
        subs=(OBJ_SUBS_PRE + type_use("typedef")),
    ),
    Ext(
        "ident",
        "identifier",
        subs=(
            OBJ_SUBS_PRE
            + [
                (
                    INTERLEAVE,
                    [
                        ((MODULE_NAME, "parameter"), "*"),
                        ("uses", "*"),
                    ],
                ),
                ((MODULE_NAME, "abstract"), "*"),
                ((MODULE_NAME, "base"), "*"),
            ]
        ),
    ),
    Ext("abstract", "boolean"),
    Ext("base", "ARI"),
    Ext(
        "const",
        "identifier",
        subs=(
            OBJ_SUBS_PRE
            + [
                (
                    INTERLEAVE,
                    [
                        ((MODULE_NAME, "parameter"), "*"),
                        ("uses", "*"),
                    ],
                ),
                ((MODULE_NAME, "init-value"), "1"),
            ]
            + type_use("const")
        ),
    ),
    Ext("init-value", "ARI"),
    Ext(
        "edd",
        "identifier",
        subs=(
            OBJ_SUBS_PRE
            + [
                (
                    INTERLEAVE,
                    [
                        ((MODULE_NAME, "parameter"), "*"),
                        ("uses", "*"),
                    ],
                ),
            ]
            + type_use("edd")
        ),
    ),
    Ext(
        "var",
        "identifier",
        subs=(
            OBJ_SUBS_PRE
            + type_use("var")
            + [
                (
                    INTERLEAVE,
                    [
                        ((MODULE_NAME, "parameter"), "*"),
                        ("uses", "*"),
                    ],
                ),
                ((MODULE_NAME, "init-value"), "?"),
            ]
        ),
    ),
    Ext(
        "ctrl",
        "identifier",
        subs=(
            OBJ_SUBS_PRE
            + [
                (
                    INTERLEAVE,
                    [
                        ((MODULE_NAME, "parameter"), "*"),
                        ("uses", "*"),
                    ],
                ),
                ((MODULE_NAME, "result"), "?"),
            ]
        ),
    ),
    Ext(
        "result",
        "identifier",
        subs=(
            [
                ("description", "?"),
                ("reference", "?"),
            ]
            + type_use("result")
        ),
    ),
    Ext(
        "oper",
        "identifier",
        subs=(
            OBJ_SUBS_PRE
            + [
                (
                    INTERLEAVE,
                    [
                        ((MODULE_NAME, "parameter"), "*"),
                        ("uses", "*"),
                    ],
                ),
                (
                    INTERLEAVE,
                    [
                        ((MODULE_NAME, "operand"), "*"),
                        ("uses", "*"),
                    ],
                ),
                ((MODULE_NAME, "result"), "?"),  # can be provided via uses
            ]
        ),
    ),
    Ext(
        "operand",
        "identifier",
        subs=(
            [
                ("description", "?"),
                ("reference", "?"),
            ]
            + type_use("operand")
        ),
    ),
    Ext(
        "sbr",
        "identifier",
        subs=(
            OBJ_SUBS_PRE
            + [
                ((MODULE_NAME, "action"), "1"),
                ((MODULE_NAME, "condition"), "1"),
                ((MODULE_NAME, "min-interval"), "?"),
                ((MODULE_NAME, "max-count"), "?"),
                ((MODULE_NAME, "init-enabled"), "?"),
            ]
        ),
    ),
    Ext(
        "tbr",
        "identifier",
        subs=(
            OBJ_SUBS_PRE
            + [
                ((MODULE_NAME, "action"), "1"),
                ((MODULE_NAME, "start"), "?"),
                ((MODULE_NAME, "period"), "1"),
                ((MODULE_NAME, "max-count"), "?"),
                ((MODULE_NAME, "init-enabled"), "?"),
            ]
        ),
    ),
    Ext("action", "ARI"),
    Ext("condition", "ARI"),
    Ext("period", "ARI"),
    Ext("start", "ARI"),
    Ext("min-interval", "ARI"),
    Ext("init-enabled", "boolean"),
    Ext("max-count", "integer"),
)


class AriChecker:
    """Verify that text is a well-formed ARI.

    If the :py:mod:`ace` module is not available this assumes any ARI is valid.
    """

    def __init__(self):
        if ari_text:
            self._dec = ari_text.Decoder()
        else:
            self._dec = None

    def __call__(self, val: str) -> bool:
        if self._dec is None:
            return True

        buf = io.StringIO(val)
        try:
            self._dec.decode(buf)
            return True
        except Exception:
            return False


def _stmt_check_namespace(ctx: context.Context, stmt: statements.Statement):
    """Verify namespace conforms to to an ADM module."""
    if not ari_text:
        return
    if not stmt.arg.startswith("ari:"):
        return

    try:
        ns_ref = ari_text.Decoder().decode(io.StringIO(stmt.arg))
    except ari_text.ParseError:
        ns_ref = None

    # check that it is a namespace reference
    if not isinstance(ns_ref, ReferenceARI) or ns_ref.ident.type_id is not None or ns_ref.ident.obj_id is not None:
        error.err_add(ctx.errors, stmt.pos, "AMM_MODULE_NS_ARI", (stmt.arg))

    # check that it agrees with module name
    module_name = stmt.main_module().arg
    if ns_ref and ns_ref.ident.module_name != module_name.casefold():
        error.err_add(ctx.errors, stmt.pos, "AMM_MODULE_NAME_NS", (module_name, stmt.arg))


def _stmt_check_ari_import_use(ctx: context.Context, stmt: statements.Statement):
    """Check that referenced modules exist and
    mark those modules as used based on ARI content."""
    if not ari_text:
        return

    mod_stmt = stmt.main_module()
    if mod_stmt is None:
        raise RuntimeError("No main module available")

    # only imported modules
    mod_map = {name: key for key, (name, _rev) in mod_stmt.i_prefixes.items()}

    def visitor(ari):
        # only care about references with absolute namespace
        if not isinstance(ari, ReferenceARI):
            return
        if ari.ident.model_id is None:
            return

        mod_prefix = mod_map.get(ari.ident.ns_id)
        if mod_prefix:
            if mod_prefix in mod_stmt.i_unused_prefixes:
                del mod_stmt.i_unused_prefixes[mod_prefix]
        else:
            mod_stmt.i_missing_prefixes[ari.ident.ns_id] = True

    ari = ari_text.Decoder().decode(io.StringIO(stmt.arg))
    ari.visit(visitor)


def _stmt_check_module_enums(ctx: context.Context, stmt: statements.Statement):
    """Check the model and org enum values for an ADM module."""
    enum_stmt = stmt.search_one((MODULE_NAME, "enum"))
    if not enum_stmt:
        error.err_add(ctx.errors, stmt.pos, "AMM_MODEL_ENUM", (stmt.arg))

    org_stmt = stmt.search_one("organization")
    enum_stmt = org_stmt.search_one((MODULE_NAME, "enum")) if org_stmt else None
    if not enum_stmt:
        error.err_add(ctx.errors, stmt.pos, "AMM_ORG_ENUM", (stmt.arg))


def _stmt_check_module_objs(ctx: context.Context, stmt: statements.Statement):
    """Verify only AMP objects are present in the module."""
    if stmt.keyword != "module":
        return
    ns_stmt = stmt.search_one("namespace")
    if ns_stmt is None or not ns_stmt.arg.startswith("ari:"):
        return

    allowed = frozenset(MODULE_STMT_ALLOW)
    for sub in stmt.substmts:
        if sub.keyword not in allowed:
            error.err_add(ctx.errors, sub.pos, "AMM_MODULE_OBJS", (keyword_to_str(sub.keyword), sub.arg))


def _stmt_check_obj_enum(ctx: context.Context, stmt: statements.Statement):
    """Check an enum value for an ADM object."""
    enum_stmt = stmt.search_one((MODULE_NAME, "enum"))
    if not enum_stmt:
        error.err_add(ctx.errors, stmt.pos, "AMM_OBJ_ENUM", (stmt.raw_keyword[1], stmt.arg))


def _stmt_check_intlabels(ctx: context.Context, stmt: statements.Statement):
    """Verify either enum or bit but not both are present."""
    has_enum = stmt.search_one("enum") is not None
    has_bit = stmt.search_one("bit") is not None
    if not has_enum and not has_bit:
        error.err_add(ctx.errors, stmt.pos, "AMM_INTLABELS", (""))
    elif has_enum and has_bit:
        error.err_add(ctx.errors, stmt.pos, "AMM_INTLABELS", ("but not both"))

    seen = set()
    for enum_stmt in stmt.search("enum"):
        val_stmt = enum_stmt.search_one("value")
        if val_stmt is None:
            error.err_add(ctx.errors, enum_stmt.pos, "AMM_INTLABELS_ENUM_VALUE", enum_stmt.arg)
        else:
            got = int(val_stmt.arg)
            if got in seen:
                error.err_add(ctx.errors, enum_stmt.pos, "AMM_INTLABELS_ENUM_VALUE", enum_stmt.arg)
            seen.add(got)

    seen = set()
    for enum_stmt in stmt.search("bit"):
        pos_stmt = enum_stmt.search_one("position")
        if pos_stmt is None:
            error.err_add(ctx.errors, enum_stmt.pos, "AMM_INTLABELS_BIT_VALUE", enum_stmt.arg)
        else:
            got = int(pos_stmt.arg)
            if got in seen:
                error.err_add(ctx.errors, enum_stmt.pos, "AMM_INTLABELS_BIT_VALUE", enum_stmt.arg)
            seen.add(got)


def _type_is_ident(ctx: context.Context, stmt: statements.Statement) -> bool:
    """Check a native 'type' statement for the AMM ident ARITYPE.

    Follows the named type through any chain of TYPEDEF objects
    (bounded) to see whether it resolves to the 'ident' built-in in
    ietf-amm, the home of the AMM ARITYPE named types.
    """
    tdef = getattr(stmt, "i_typedef", None)
    seen = set()
    while tdef is not None and len(seen) < 4:
        if tdef in seen:
            return False
        seen.add(tdef)
        if tdef.i_module.arg == MODULE_NAME:
            # ietf-amm is the home of the AMM ARITYPE named types
            return tdef.arg == "ident"
        # follow the TYPEDEF object's own type statement
        inner = tdef.search_one("type")
        if inner is None:
            return False
        prefix, name = util.split_identifier(inner.arg)
        if prefix is None:
            tdef = tdef.i_module.i_typedefs.get(name)
        else:
            pmod = util.prefix_to_module(tdef.i_module, prefix, inner.pos, ctx.errors)
            tdef = pmod.i_typedefs.get(name) if pmod else None
    return False


def _stmt_check_enum_unique(ctx: context.Context, stmt: statements.Statement):
    for obj_kywd in AMM_OBJ_NAMES:
        obj_stmts = stmt.search(obj_kywd)
        # (migration) native identities with an AMM code point share
        # the IDENT object section with amm:ident objects
        if obj_kywd == (MODULE_NAME, "ident"):
            obj_stmts = list(obj_stmts) + [
                i for i in stmt.search("identity") if i.search_one((MODULE_NAME, "enum")) is not None
            ]
        seen_enum = set()
        for obj_stmt in obj_stmts:
            enum_stmt = obj_stmt.search_one((MODULE_NAME, "enum"))
            if enum_stmt is None:
                continue
            enum_val = int(enum_stmt.arg)
            if enum_val in seen_enum:
                error.err_add(ctx.errors, obj_stmt.pos, "AMM_OBJ_ENUM_UNIQUE", (obj_kywd[1], enum_stmt.arg))
            seen_enum.add(enum_val)


def _stmt_check_documentation(ctx: context.Context, stmt: statements.Statement):
    if stmt.search_one("description") is None:
        error.err_add(ctx.errors, stmt.pos, "AMM_DOC_DESCRIPTION", (keyword_to_str(stmt.keyword), stmt.arg))
