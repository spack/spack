% Copyright Spack Project Developers. See COPYRIGHT file for details.
%
% SPDX-License-Identifier: (Apache-2.0 OR MIT)

%=============================================================================
% This logic program implements Spack's concretizer
%=============================================================================

% ID of the nodes in the "root" link-run sub-DAG
#const min_dupe_id = 0.

#const direct_link_run = 0.
#const direct_build = 1.

% Allow clingo to create nodes
{ attr("node", node(0..X-1, Package))         } :- max_dupes(Package, X), not virtual(Package).
{ attr("virtual_node", node(0..X-1, Package)) } :- max_dupes(Package, X), virtual(Package).

%%%%
% Rules to prevent symmetry on duplicates
%%%%

duplicate_penalty(node(ID1, Package), 1, "version")
  :- attr("node", node(ID1, Package)), attr("node", node(ID2, Package)),
     version_weight(node(ID1, Package), Weight1), version_weight(node(ID2, Package), Weight2),
     multiple_unification_sets(Package),
     ID2 = ID1 + 1, Weight2 < Weight1,
     max_dupes(Package, X), X > 1, ID2 < X.

% We can enforce this, and hope the grounder generates fewer rules
:- provider_weight(ProviderNode1, node(ID1, Virtual), Weight1),
   provider_weight(ProviderNode2, node(ID2, Virtual), Weight2),
   ID2 = ID1 + 1, Weight2 < Weight1,
   max_dupes(Virtual, X), X > 1, ID2 < X.

% Symmetry-breaking rule. Two nodes of a language virtual, each with one provider
% of the same package, are numbered like their providers
:- provider(node(ProviderID1, Provider), node(ID1, Language)),
   provider(node(ProviderID2, Provider), node(ID2, Language)),
   language(Language), ID1 < ID2, ProviderID2 < ProviderID1,
   not multiple_providers(node(ID1, Language)),
   not multiple_providers(node(ID2, Language)).

% Anonymous variables that appear only in negative body literals like `not
% foo(..., _, ...)` are projected implicitly by clingo v5, but not in clingo
% v6. Each predicate below is the explicit projection of an existing predicate
% that replaces such a body literal elsewhere in the program, letting the same
% encoding work on all supported clingo versions with no per-version flags.

has_provider(VirtualNode) :- provider(_, VirtualNode).
is_provider_of_virtual(ProviderNode, Virtual) :- provider(ProviderNode, node(_, Virtual)).
any_provider_for(Provider, Virtual) :- provider(node(_, Provider), node(_, Virtual)).
any_reused_provider_for(Provider, Virtual) :- reused_provider(node(_, Provider), node(_, Virtual)).
provides_language(ProviderNode, Language) :- provider(ProviderNode, node(_, Language)).
has_provider_weight_config(Virtual, Provider) :- provider_weight_from_config(Virtual, Provider, _).
virtual_has_incoming_edges(Virtual) :- attr("virtual_on_incoming_edges", _, Virtual).
virtual_is_a_root(Virtual) :- attr("virtual_root", node(_, Virtual)).
has_virtual_on_edge_to(ParentNode, ChildPkg, Virtual) :- attr("virtual_on_edge", ParentNode, node(_, ChildPkg), Virtual).

node_has_namespace(PackageNode) :- attr("namespace", PackageNode, _).
node_has_namespace_set(PackageNode) :- attr("namespace_set", PackageNode, _).
in_unification_set(PackageNode) :- unification_set(_, PackageNode).
has_condition_set_node(PackageNode, A1) :- condition_set(PackageNode, node(_, A1)).
has_imposed_node(PackageNode, A1) :- imposed_nodes(PackageNode, node(_, A1)).
is_a_subcondition(ConditionID) :- subcondition(ConditionID, _).
has_a_subcondition(ConditionID) :- subcondition(_, ConditionID).
has_requirement_conditional(Package, X) :- requirement_conditional(Package, X, _).
has_requirement_message(Package, X) :- requirement_message(Package, X, _).

node_has_any_compiler(PackageNode) :- node_compiler(_, PackageNode).
pkg_has_any_compiler(PkgName) :- node_compiler(_, node(_, PkgName)).

has_concrete_build_dep(ParentNode, BuildDep) :- attr("concrete_build_dependency", ParentNode, BuildDep, _).
is_self_build_req(PackageNode) :- self_build_requirement(_, PackageNode).
hash_is_assigned(Hash) :- attr("hash", _, Hash).
hash_imposes_node_flag(Hash, Pkg, FlagType, Flag) :- imposed_constraint(Hash, "node_flag", Pkg, node_flag(FlagType, Flag, _, _)).

pkg_has_variant(PackageNode, Variant) :- node_has_variant(PackageNode, Variant, _).
node_has_variant_value(PackageNode, Variant) :- attr("variant_value", PackageNode, Variant, _).
has_pkg_yaml_variant_default(Package, VName) :- variant_default_value_from_packages_yaml(Package, VName, _).
has_cli_variant_default(Package, VName) :- attr("variant_default_value_from_cli", node(min_dupe_id, Package), VName, _).
has_variant_penalty_fact(Pkg, VID, Val) :- pkg_fact(Pkg, variant_penalty(VID, Val, _)).
pkg_has_literal_flag_set(PackageNode, FlagType) :- attr("node_flag_set", PackageNode, node_flag(FlagType, _, _, "literal")).
has_target_weight(PackageNode) :- node_target_weight(PackageNode, _).

% Integrity constraints on DAG nodes
:- attr("root", PackageNode), not attr("node", PackageNode).
:- attr("version", PackageNode, _), not attr("node", PackageNode), not attr("virtual_node", PackageNode).
:- attr("node_version_satisfies", PackageNode, _), not attr("node", PackageNode), not attr("virtual_node", PackageNode).
:- attr("hash", PackageNode, _), not attr("node", PackageNode).
:- attr("node_platform", PackageNode, _), not attr("node", PackageNode).
:- attr("node_os", PackageNode, _), not attr("node", PackageNode).
:- attr("node_target", PackageNode, _), not attr("node", PackageNode).
:- attr("variant_value", PackageNode, _, _), not attr("node", PackageNode).
:- attr("node_flag", PackageNode, _), not attr("node", PackageNode).
:- attr("depends_on", ParentNode, _, _), not attr("node", ParentNode).
:- attr("depends_on", _, ChildNode, _), not attr("node", ChildNode).
:- attr("virtual_node", VirtualNode), not has_provider(VirtualNode).
:- provider(_, VirtualNode), not attr("virtual_node", VirtualNode).
:- provider(PackageNode, _), not attr("node", PackageNode).
:- node_has_variant(PackageNode, _, _), not attr("node", PackageNode).
:- attr("variant_set", PackageNode, _, _), not attr("node", PackageNode).
:- variant_is_propagated(PackageNode, _), not attr("node", PackageNode).

:- attr("root", node(ID, PackageNode)), ID > min_dupe_id.

% Nodes in the "root" unification set cannot depend on non-root nodes if the dependency is "link" or "run"
:- attr("depends_on", node(min_dupe_id, Package), node(ID, _), "link"), ID != min_dupe_id, unification_set("root", node(min_dupe_id, Package)).
:- attr("depends_on", node(min_dupe_id, Package), node(ID, _), "run"),  ID != min_dupe_id, unification_set("root", node(min_dupe_id, Package)).

% Namespaces are statically assigned by a package fact if not otherwise set
error(100, "{0} does not have a namespace", Package) :- attr("node", node(ID, Package)),
   not node_has_namespace(node(ID, Package)).

error(100, "{0} cannot come from both {1} and {2} namespaces", Package, NS1, NS2) :- attr("node", node(ID, Package)),
   attr("namespace", node(ID, Package), NS1),
   attr("namespace", node(ID, Package), NS2),
   NS1 < NS2.

attr("namespace", node(ID, Package), Namespace) :- attr("namespace_set", node(ID, Package), Namespace).
attr("namespace", node(ID, Package), Namespace)
  :- attr("node", node(ID, Package)),
     not node_has_namespace_set(node(ID, Package)),
     pkg_fact(Package, namespace(Namespace)).

% Rules on "unification sets", i.e. on sets of nodes allowing a single configuration of any given package
unify(SetID, PackageName) :- unification_set(SetID, node(_, PackageName)).

error(100000, "Cannot have multiple nodes for {0} in the same unification set {1}", PackageName, SetID)
  :- 2 { unification_set(SetID, node(_, PackageName)) }, unify(SetID, PackageName).

unification_set("root", PackageNode) :- attr("root", PackageNode).
unification_set("root", PackageNode) :- attr("virtual_root", PackageNode).

% A package with a dependency that *is not* build belongs to the same unification set as the parent
unification_set(SetID, ChildNode) :- attr("depends_on", ParentNode, ChildNode, Type), Type != "build", unification_set(SetID, ParentNode).

% A separate unification set can be created if any of the build dependencies can be duplicated
needs_build_unification_set(ParentNode) :- attr("depends_on", ParentNode, _, "build").

% If any of the build dependencies can be duplicated, they can go into any ("build", ID) set
unification_set(("build", ID), node(X, Child))
  :- attr("depends_on", ParentNode, node(X, Child), "build"),
     build_set_id(ParentNode, ID).

% A virtual that is on an edge of non-build type belongs to the same unification set as the parent of the provider.
% The provider is projected out into virtual_nonbuild_edge so the unification_set rule does not ground once per provider.
virtual_nonbuild_edge(ParentNode, VirtualNode) :- virtual_on_edge(ParentNode, _, VirtualNode, Type), Type != "build".
unification_set(SetID, VirtualNode) :-
  virtual_nonbuild_edge(ParentNode, VirtualNode),
  unification_set(SetID, ParentNode).

% A virtual that is on a build edge, goes in the build set id of the parent of the provider.
% The provider is projected out into virtual_build_edge so the unification_set rule does not ground once per provider.
virtual_build_edge(ParentNode, VirtualNode) :- virtual_on_edge(ParentNode, _, VirtualNode, "build").
unification_set(("build", ID), VirtualNode) :-
  virtual_build_edge(ParentNode, VirtualNode),
  build_set_id(ParentNode, ID).

% Needed for reused dependencies. A reused dependency has its build edges trimmed, so we
% only care about the non-build edges.
unification_set(SetID, node(VirtualID, Virtual)) :-
  concrete(ParentNode),
  attr("virtual_on_edge", ParentNode, ProviderNode, Virtual),
  provider(ProviderNode, node(VirtualID, Virtual)),
  unification_set(SetID, ParentNode).

% Limit the number of unification sets to a reasonable number to avoid combinatorial explosion
#const max_build_unification_sets = 4.
1 { build_set_id(ParentNode, 0..max_build_unification_sets-1) } 1 :- needs_build_unification_set(ParentNode).


% Compute sub-sets of the nodes, if requested. These can be either the nodes connected
% to another node by "link" edges, or the nodes connected to another node by "link and
% "run" edges.

compute_closure(node(ID, Package), "linkrun")  :-
  condition_requirement(_, "closure", Package, _, "linkrun"),
  attr("node", node(ID, Package)).

attr("closure", PackageNode, DependencyNode, "linkrun") :-
  attr("depends_on", PackageNode, DependencyNode, "link"),
  not provides_language(DependencyNode, Language) : language(Language);
  compute_closure(PackageNode, "linkrun").

attr("closure", PackageNode, DependencyNode, "linkrun") :-
  attr("depends_on", PackageNode, DependencyNode, "run"),
  not provides_language(DependencyNode, Language) : language(Language);
  compute_closure(PackageNode, "linkrun").

attr("closure", PackageNode, DependencyNode, "linkrun") :-
  attr("depends_on", ParentNode, DependencyNode, "link"),
  not provides_language(DependencyNode, Language) : language(Language);
  attr("closure", PackageNode, ParentNode, "linkrun"),
  compute_closure(PackageNode, "linkrun").

attr("closure", PackageNode, DependencyNode, "linkrun") :-
  attr("depends_on", ParentNode, DependencyNode, "run"),
  not provides_language(DependencyNode, Language) : language(Language);
  attr("closure", PackageNode, ParentNode, "linkrun"),
  compute_closure(PackageNode, "linkrun").

related(NodeA, NodeB) :- attr("closure", NodeA, NodeB, "linkrun").

% Do not allow split dependencies, for now. This ensures that we don't construct graphs where e.g.
% a python extension depends on setuptools@63.4 as a run dependency, but uses e.g. setuptools@68
% as a build dependency.
%
% We'll need to relax the rule before we get to actual cross-compilation
:- depends_on(ParentNode, node(X, Dependency)), depends_on(ParentNode, node(Y, Dependency)), X < Y.

#defined multiple_unification_sets/1.
#defined runtime/1.

%----
% Rules to break symmetry and speed-up searches
%----

% In the "root" unification set only ID = 0 are allowed
:- unification_set("root", node(ID, _)), ID != 0.

% Build-set IDs are interchangeable labels, so forbid gaps to avoid churn when searching.
build_set_used(ID) :- build_set_id(_, ID).
:- build_set_used(ID), ID > 0, not build_set_used(ID-1).

% In the "root" unification set we allow only packages from the link-run possible subDAG
:- unification_set("root", node(_, Package)), not possible_in_link_run(Package), not virtual(Package).

% Each node must belong to at least one unification set
:- attr("node", PackageNode), not in_unification_set(PackageNode).

% Cannot have a node with an ID, if lower ID of the same package are not used
:- attr("node", node(ID1, Package)),
   not attr("node", node(ID2, Package)),
   max_dupes(Package, X), ID1=0..X-1, ID2=0..X-1, ID2 < ID1.

:- attr("virtual_node", node(ID1, Package)),
   not attr("virtual_node", node(ID2, Package)),
   max_dupes(Package, X), ID1=0..X-1, ID2=0..X-1, ID2 < ID1.

% Prefer to assign lower ID to virtuals associated with a lower penalty provider
:- not unification_set("root", node(X, Virtual)),
   not unification_set("root", node(Y, Virtual)),
   X < Y,
   provider_weight(_, node(X, Virtual), WeightX),
   provider_weight(_, node(Y, Virtual), WeightY),
   WeightY < WeightX.


%-----------------------------------------------------------------------------
% Map literal input specs to facts that drive the solve
%-----------------------------------------------------------------------------

% TODO: literals, at the moment, can only influence the "root" unification set. This needs to be extended later.

% Node attributes that need custom rules in ASP, e.g. because they involve multiple nodes
node_attributes_with_custom_rules("depends_on").
node_attributes_with_custom_rules("virtual_on_edge").
node_attributes_with_custom_rules("provider_set").
node_attributes_with_custom_rules("concrete_variant_request").
node_attributes_with_custom_rules("closure").

trigger_condition_holds(TriggerID, node(min_dupe_id, Package)) :-
  solve_literal(TriggerID),
  pkg_fact(Package, condition_trigger(_, TriggerID)),
  literal(TriggerID).

trigger_node(TriggerID, Node, Node) :-
  trigger_condition_holds(TriggerID, Node),
  literal(TriggerID).

% Since we trigger the existence of literal nodes from a condition, we need to construct the condition_set/2
mentioned_in_literal(Root, Mentioned) :- mentioned_in_literal(TriggerID, Root, Mentioned), solve_literal(TriggerID).
literal_node(Root, node(min_dupe_id, Root)) :-  mentioned_in_literal(Root, Root).

1 { literal_node(Root, node(0..Y-1, Mentioned)) : max_dupes(Mentioned, Y) } 1 :-
  mentioned_in_literal(Root, Mentioned), Mentioned != Root.

build_dependency_of_literal_node(LiteralNode, node(X, BuildDependency)) :-
  literal_node(Root, LiteralNode),
  build(LiteralNode),
  build_requirement(LiteralNode, node(X, BuildDependency)),
  attr("direct_dependency", LiteralNode, node_requirement("node", BuildDependency)).

condition_set(node(min_dupe_id, Root), LiteralNode) :- literal_node(Root, LiteralNode).
condition_set(LiteralNode, BuildNode) :- build_dependency_of_literal_node(LiteralNode, BuildNode).

% A '^dependency' of an input spec must be a direct dependency of the root, of any type, or be reached
% from the root through "link" and "run" edges only. Spec.satisfies uses the same rule.
literal_dependency(Root, Dependency) :- literal_dependency(TriggerID, Root, Dependency), solve_literal(TriggerID).

% Only nodes with the minimum ID are considered, since the others cannot be reached from a root
link_run_edge(node(min_dupe_id, Parent), node(min_dupe_id, Child)) :-
  attr("depends_on", node(min_dupe_id, Parent), node(min_dupe_id, Child), "link").
link_run_edge(node(min_dupe_id, Parent), node(min_dupe_id, Child)) :-
  attr("depends_on", node(min_dupe_id, Parent), node(min_dupe_id, Child), "run").

% The provider is projected out, so the literal_closure rule does not ground once per provider
link_run_virtual_edge(ParentNode, node(X, Virtual)) :-
  literal_dependency(_, Virtual),
  attr("virtual_on_edge", ParentNode, ProviderNode, Virtual),
  link_run_edge(ParentNode, ProviderNode),
  provider(ProviderNode, node(X, Virtual)).

literal_closure(Root, node(min_dupe_id, Root)) :- literal_dependency(Root, _).
literal_closure(Root, ChildNode) :- literal_closure(Root, ParentNode), link_run_edge(ParentNode, ChildNode).
literal_closure(Root, VirtualNode) :- literal_closure(Root, ParentNode), link_run_virtual_edge(ParentNode, VirtualNode).

literal_is_connected(Root, node(X, Dependency)) :-
  literal_dependency(Root, Dependency),
  literal_closure(Root, node(X, Dependency)).
literal_is_connected(Root, node(X, Dependency)) :-
  literal_dependency(Root, Dependency),
  depends_on(node(min_dupe_id, Root), node(X, Dependency)).
literal_is_connected(Root, node(X, Virtual)) :-
  literal_dependency(Root, Virtual),
  attr("virtual_on_edge", node(min_dupe_id, Root), ProviderNode, Virtual),
  provider(ProviderNode, node(X, Virtual)).

literal_is_disconnected(Root, node(X, Dependency)) :-
  literal_dependency(Root, Dependency),
  literal_node(Root, node(X, Dependency)),
  not literal_is_connected(Root, node(X, Dependency)).

% The weight is higher than the one of a version that is not satisfied. Otherwise, for a root that needs
% 'bar@2:' by default, 'foo ^bar@1' would turn off the dependency on 'bar' to report this error.
error(20000, "'{0}' is not a direct 'build' or 'test' dependency of '{1}', nor a transitive 'link' or 'run' dependency of it", Dependency, Root)
  :- literal_is_disconnected(Root, node(X, Dependency)).

% Disconnected nodes, and the providers of disconnected virtuals, are in the "disconnected" unification
% set. They may be in no other set, and each node must be in at least one.
disconnected_node(Node) :- literal_is_disconnected(_, Node).
disconnected_node(ProviderNode) :- literal_is_disconnected(_, VirtualNode), provider(ProviderNode, VirtualNode).

% This is needed trigger the error above, instead of the integrity constraint that makes the problem unsat
unification_set("disconnected", Node) :- disconnected_node(Node).

attr("virtual_on_incoming_edges", ProviderNode, Virtual)
  :- disconnected_node(node(X, Virtual)),
     provider(ProviderNode, node(X, Virtual)).

:- build_dependency_of_literal_node(LiteralNode, BuildNode),
   not attr("depends_on", LiteralNode, BuildNode, "build").

% Discriminate between "roots" that have been explicitly requested, and roots that are deduced from "virtual roots"
explicitly_requested_root(node(min_dupe_id, Package)) :-
  solve_literal(TriggerID),
  trigger_and_effect(Package, TriggerID, EffectID),
  imposed_constraint(EffectID, "root", Package).


#defined concretize_everything/0.
#defined literal/1.
#defined literal_dependency/3.

% Attributes for node packages which must have a single value
attr_single_value("version").
attr_single_value("node_platform").
attr_single_value("node_os").
attr_single_value("node_target").

node_has_single_value_attr(node(ID, Package), Attribute) :-
  attr(Attribute, node(ID, Package), _).

% Error when no attribute is selected
error(10000, no_value_error, Attribute, Package)
  :- attr("node", node(ID, Package)),
     attr_single_value(Attribute),
     not node_has_single_value_attr(node(ID, Package), Attribute).

% Error when multiple attr need to be selected
error(100, multiple_values_error, Attribute, Package)
  :- attr("node", node(ID, Package)),
     not multiple_values_explained(node(ID, Package), Attribute),
     attr_single_value(Attribute),
     2 { attr(Attribute, node(ID, Package), Value) }.

%-----------------------------------------------------------------------------
% Version semantics
%-----------------------------------------------------------------------------

version_declared(Package, Version) :- pkg_fact(Package, version_order(Version, _)).

% If something is a package, it has only one version and that must be a
% declared version.
% We allow clingo to choose any version(s), and infer an error if there
% is not precisely one version chosen. Error facts are heavily optimized
% against to ensure they cannot be inferred when a non-error solution is
% possible

version_constraint_satisfied(node(ID,Package), Constraint) :-
    attr("version", node(ID,Package), Version),
    pkg_fact(Package, version_order(Version, VersionIdx)),
    pkg_fact(Package, version_range(Constraint, MinIdx, MaxIdx)),
    VersionIdx >= MinIdx, VersionIdx <= MaxIdx.

% Pick a single version among the possible ones
1 { choose_version(node(ID, Package), Version) : version_declared(Package, Version) } 1 :- attr("node", node(ID, Package)).

% To choose the "fake" version of virtual packages, we need a separate rule.
% Note that a virtual node may or may not have a version, but cannot have more than one.
{ choose_version(node(ID, Package), Version) : version_declared(Package, Version) } 1
  :- attr("virtual_node", node(ID, Package)),
     virtual(Package).

#defined compiler_package/1.

attr("version", node(ID, Package), Version) :- choose_version(node(ID, Package), Version).

% we can't use a weight from an installed spec if we are building it
% and vice-versa

1 { allowed_origins(Origin): pkg_fact(Package, version_origin(Version, Origin)),
    Origin != "installed", Origin != "packages_yaml"}
  :- attr("version", node(ID, Package), Version),
     build(node(ID, Package)).

% We cannot use a version declared for an installed package if we end up building it
:- not pkg_fact(Package, version_origin(Version, "installed")),
   not pkg_fact(Package, version_origin(Version, "installed_git_version")),
   attr("version", node(ID, Package), Version),
   concrete(node(ID, Package)).

version_weight(node(ID, Package), Weight)
  :- attr("version", node(ID, Package), Version),
     attr("node", node(ID, Package)),
     pkg_fact(Package, version_declared(Version, Weight)).

% More specific error message if the version cannot satisfy some constraint
% Otherwise covered by `no_version_error` and `versions_conflict_error`.
error(10000, "Cannot satisfy '{0}@{1}'", Package, Constraint)
  :- attr("node_version_satisfies", node(ID, Package), Constraint),
     not version_constraint_satisfied(node(ID,Package), Constraint).

attr("node_version_satisfies", node(ID, Package), Constraint)
  :- version_constraint_satisfied(node(ID, Package), Constraint).


% if a version needs a commit or has one it can use the commit variant
can_accept_commit(Package, Version) :- pkg_fact(Package, version_needs_commit(Version)).
can_accept_commit(Package, Version) :- pkg_fact(Package, version_has_commit(Version, _)).

% Specs with a commit variant can't use versions that don't need commits
error(10, "Cannot use commit variant with '{0}@={1}'", Package, Version)
  :- attr("version", node(ID, Package), Version),
     not can_accept_commit(Package, Version),
     attr("variant_value", node(ID, Package), "commit", _).

error(10, "Commit '{0}' must match package.py value '{1}' for '{2}@={3}'", Vsha, Psha, Package, Version)
  :- attr("version", node(ID, Package), Version),
     attr("variant_value", node(ID, Package), "commit", Vsha),
     pkg_fact(Package, version_has_commit(Version, Psha)),
     Vsha != Psha.

% Which nodes are subject to the deprecation policy, per the global 'deprecation_scope':
% 'all' checks every node in the DAG, 'runtime' checks the root unification set, i.e. the
% non-build closure of the roots (link, run, and test edges), plus anything that would be built.
%
% This uses the already-computed 'root' unification set rather than a dedicated link/run
% closure, which avoids the extra grounding cost. The only difference is 'test' edges, so
% under 'runtime' scope concretization is slightly stricter than the install-time gate, which
% walks link/run only.
node_in_deprecation_scope(node(ID, Package)) :-
    attr("node", node(ID, Package)), deprecation_scope("all").

node_in_deprecation_scope(node(ID, Package)) :-
    unification_set("root", node(ID, Package)), deprecation_scope("runtime").

% Under 'runtime' also gate what we would compile; reused nodes are concrete, hence not 'build'
node_in_deprecation_scope(node(ID, Package)) :-
    build(node(ID, Package)), deprecation_scope("runtime").

% Labels fixed on a node by the patches applied to it

deprecation_label_fixed(node(ID, Package), Label) % same recipe patch()
  :- pkg_fact(Package, deprecation_fix(CondID, Label)),
     condition_holds(CondID, node(ID, Package)),
     build(node(ID, Package)).

deprecation_label_fixed(node(ID, Package), Label) % depends_on(..., patches=...)
  :- pkg_fact(Parent, dependency_deprecation_fix(ParentCondID, Package, CondID, Label)),
     condition_holds(ParentCondID, node(ParentID, Parent)),
     depends_on(node(ParentID, Parent), node(ID, Package)),
     condition_holds(CondID, node(ID, Package)),
     build(node(ID, Package)).

deprecation_label_fixed(node(ID, Package), Label)  % reused node
  :- attr("hash", node(ID, Package), Hash),
     reused_deprecation_fix(Hash, Label).

% Only the directives and labels the policy refuses are emitted.
% A directive without labels is an error on every node it matches,
% one with labels is an error for each label not fixed by a patch
deprecated_node(node(ID, Package), DeprecationID)
  :- pkg_fact(Package, deprecation_directive(DeprecationID, CondID)),
     condition_holds(CondID, node(ID, Package)),
     not external(node(ID, Package)),
     node_in_deprecation_scope(node(ID, Package)).

deprecation_has_labels(Package, DeprecationID)
  :- pkg_fact(Package, deprecation_label(DeprecationID, _)).

error(1, "deprecated_error", Package, DeprecationID)
  :- deprecated_node(node(ID, Package), DeprecationID),
     not deprecation_has_labels(Package, DeprecationID).

error(1, "deprecated_error", Package, DeprecationID, Label)
  :- deprecated_node(node(ID, Package), DeprecationID),
     pkg_fact(Package, deprecation_label(DeprecationID, Label)),
     not deprecation_label_fixed(node(ID, Package), Label).

#defined reused_deprecation_fix/2.
#defined deprecation_scope/1.

%-----------------------------------------------------------------------------
% Spec conditions and imposed constraints
%
% Given Spack directives like these:
%    depends_on("foo@1.0+bar", when="@2.0+variant")
%    provides("mpi@2:", when="@1.9:")
%
% The conditions are `@2.0+variant` and `@1.9:`, and the imposed constraints
% are `@1.0+bar` on `foo` and `@2:` on `mpi`.
%-----------------------------------------------------------------------------
% conditions are specified with `condition_requirement` and hold when
% corresponding spec attributes hold.

% A "condition_set(PackageNode, _)" is the set of nodes on which PackageNode can require / impose conditions
condition_set(PackageNode, PackageNode) :- attr("node", PackageNode).
condition_set(PackageNode, VirtualNode) :- provider(PackageNode, VirtualNode).
condition_set(PackageNode, DependencyNode) :- condition_set(PackageNode, PackageNode), depends_on(PackageNode, DependencyNode).
condition_set(ID, VirtualNode) :- condition_set(ID, PackageNode), provider(PackageNode, VirtualNode).
% A virtual inherits its provider's condition set, but only when the virtual can originate a
% condition. condition_set keyed by a node is only consumed when that node has a trigger id, so
% the entry is useless for a virtual without one.
virtual_has_trigger(Virtual) :- pkg_fact(Virtual, trigger_id(_)).
condition_set(node(VID, Virtual), X) :-
  provider(PackageNode, node(VID, Virtual)),
  condition_set(PackageNode, X),
  virtual_has_trigger(Virtual).

condition_packages(ID, A1) :- condition_requirement(ID, _, A1).
condition_packages(ID, A1) :- condition_requirement(ID, _, A1, _).
condition_packages(ID, A1) :- condition_requirement(ID, _, A1, _, _).
condition_packages(ID, A1) :- condition_requirement(ID, _, A1, _, _, _).

trigger_node(ID, node(PackageID, Package), node(PackageID, Package)) :- pkg_fact(Package, trigger_id(ID)), attr("node", node(PackageID, Package)).
trigger_node(ID, node(PackageID, Package), node(VirtualID, Virtual)) :- pkg_fact(Virtual, trigger_id(ID)), provider(node(PackageID, Package), node(VirtualID, Virtual)).

% This is the "real node" that triggers the request, e.g. if the request started from "mpi" this is the mpi provider
trigger_real_node(ID, PackageNode) :- trigger_node(ID, PackageNode, _).

% This is the requestor node, which may be a "real" or a "virtual" node
trigger_requestor_node(ID, RequestorNode) :- trigger_node(ID, _, RequestorNode).

trigger_package_requirement(TriggerNode, A1) :-
  trigger_real_node(ID, TriggerNode),
  condition_packages(ID, A1).

condition_nodes(PackageNode, node(X, A1))
  :- trigger_package_requirement(PackageNode, A1),
     condition_set(PackageNode, node(X, A1)),
     not self_build_requirement(PackageNode, node(X, A1)).

cannot_hold(TriggerID, PackageNode)
  :- condition_packages(TriggerID, A1),
     not has_condition_set_node(PackageNode, A1),
     trigger_real_node(TriggerID, PackageNode),
     attr("node", PackageNode).

% Aggregates generic condition requirements with TriggerID, to see if a condition holds
trigger_condition_holds(ID, RequestorNode) :-
  trigger_node(ID, PackageNode, RequestorNode);
  satisfied(trigger(PackageNode), condition_requirement(Name, A1))         : condition_requirement(ID, Name, A1);
  satisfied(trigger(PackageNode), condition_requirement(Name, A1, A2))     : condition_requirement(ID, Name, A1, A2);
  satisfied(trigger(PackageNode), condition_requirement(Name, A1, A2, A3)) : condition_requirement(ID, Name, A1, A2, A3);
  satisfied(trigger(PackageNode), condition_requirement(Name, A1, A2, A3, A4)) : condition_requirement(ID, Name, A1, A2, A3, A4);
  not cannot_hold(ID, PackageNode).


%%%%
% Conditions verified on actual nodes in the DAG
%%%%

% Here we project out the trigger ID from condition requirements, so that we can reduce the space
% of satisfied facts below. All we care about below is if a condition is met (e.g. a node exists
% in the DAG), we don't care instead about *which* rule is requesting that.
generic_condition_requirement(Name, A1)             :- condition_requirement(ID, Name, A1).
generic_condition_requirement(Name, A1, A2)         :- condition_requirement(ID, Name, A1, A2).
generic_condition_requirement(Name, A1, A2, A3)     :- condition_requirement(ID, Name, A1, A2, A3).
generic_condition_requirement(Name, A1, A2, A3, A4) :- condition_requirement(ID, Name, A1, A2, A3, A4).

satisfied(trigger(PackageNode), condition_requirement(Name, A1)) :-
  attr(Name, node(X, A1)),
  generic_condition_requirement(Name, A1),
  condition_nodes(PackageNode, node(X, A1)).

satisfied(trigger(PackageNode), condition_requirement(Name, A1, A2)) :-
  attr(Name, node(X, A1), A2),
  generic_condition_requirement(Name, A1, A2),
  condition_nodes(PackageNode, node(X, A1)).

satisfied(trigger(PackageNode), condition_requirement(Name, A1, A2, A3)) :-
  attr(Name, node(X, A1), A2, A3),
  generic_condition_requirement(Name, A1, A2, A3),
  condition_nodes(PackageNode, node(X, A1)),
  not node_attributes_with_custom_rules(Name).

satisfied(trigger(PackageNode), condition_requirement(Name, A1, A2, A3, A4)) :-
  attr(Name, node(X, A1), A2, A3, A4),
  generic_condition_requirement(Name, A1, A2, A3, A4),
  condition_nodes(PackageNode, node(X, A1)).

% depends_on edges that match a condition requirement, joined with condition_nodes below.
attr_depends_on_for_requirement(node(X, A1), node(Y, A2), A3) :-
  attr("depends_on", node(X, A1), node(Y, A2), A3),
  generic_condition_requirement("depends_on", A1, A2, A3).

satisfied(trigger(PackageNode), condition_requirement("depends_on", A1, A2, A3)) :-
  attr_depends_on_for_requirement(node(X, A1), node(Y, A2), A3),
  condition_nodes(PackageNode, node(X, A1)),
  condition_nodes(PackageNode, node(Y, A2)).

satisfied(trigger(PackageNode), condition_requirement("concrete_variant_request", A1, A2, A3)) :-
  generic_condition_requirement("concrete_variant_request", A1, A2, A3),
  condition_nodes(PackageNode, node(X, A1)).

satisfied(trigger(PackageNode), condition_requirement("closure", A1, A2, A3)) :-
  attr("closure", node(X, A1), node(_, A2), A3),
  generic_condition_requirement("closure", A1, A2, A3),
  condition_nodes(PackageNode, node(X, A1)).

% virtual_on_edge edges that match a condition requirement, joined with condition_nodes below.
attr_virtual_on_edge_for_requirement(node(X, A1), node(Y, A2), A3) :-
  attr("virtual_on_edge", node(X, A1), node(Y, A2), A3),
  generic_condition_requirement("virtual_on_edge", A1, A2, A3).

satisfied(trigger(PackageNode), condition_requirement("virtual_on_edge", A1, A2, A3)) :-
  attr_virtual_on_edge_for_requirement(node(X, A1), node(Y, A2), A3),
  condition_nodes(PackageNode, node(X, A1)),
  condition_nodes(PackageNode, node(Y, A2)).

%%%%
% Conditions verified on pure build deps of reused nodes
%%%%

satisfied(trigger(PackageNode), condition_requirement("node", A1)) :-
  trigger_real_node(ID, PackageNode),
  reused_provider(PackageNode, _),
  condition_requirement(ID, "node", A1).

satisfied(trigger(PackageNode), condition_requirement("virtual_node", A1)) :-
  trigger_real_node(ID, PackageNode),
  reused_provider(PackageNode, node(_, A1)),
  condition_requirement(ID, "virtual_node", A1).

satisfied(trigger(PackageNode), condition_requirement("virtual_on_incoming_edges", A1, A2)) :-
  trigger_real_node(ID, PackageNode),
  reused_provider(node(Hash, A1), node(Hash, A2)),
  condition_requirement(ID, "virtual_on_incoming_edges", A1, A2).

satisfied(trigger(node(Hash, Package)), condition_requirement(Name, Package, A1)) :-
  trigger_real_node(ID, node(Hash, Package)),
  reused_provider(node(Hash, Package), node(Hash, Language)),
  hash_attr(Hash, Name, Package, A1),
  condition_requirement(ID, Name, Package, A1).

satisfied(trigger(node(Hash, Package)), condition_requirement("node_version_satisfies", Package, VersionConstraint)) :-
  trigger_real_node(ID, node(Hash, Package)),
  reused_provider(node(Hash, Package), node(Hash, Language)),
  hash_attr(Hash, "version", Package, Version),
  condition_requirement(ID, "node_version_satisfies", Package, VersionConstraint),
  pkg_fact(Package, version_order(Version, VersionIdx)),
  pkg_fact(Package, version_range(VersionConstraint, MinIdx, MaxIdx)),
  VersionIdx >= MinIdx, VersionIdx <= MaxIdx.

satisfied(trigger(node(Hash, Package)), condition_requirement(Name, Package, A1, A2)) :-
  trigger_real_node(ID, node(Hash, Package)),
  reused_provider(node(Hash, Package), node(Hash, Language)),
  hash_attr(Hash, Name, Package, A1, A2),
  condition_requirement(ID, Name, Package, A1, A2).


condition_with_concrete_variant(ID, Package, Variant) :- condition_requirement(ID, "concrete_variant_request", Package, Variant, _).

cannot_hold(ID, PackageNode) :-
  not attr("variant_value", node(X, A1), Variant, Value),
  condition_with_concrete_variant(ID, A1, Variant),
  condition_requirement(ID, "concrete_variant_request", A1, Variant, Value),
  condition_nodes(PackageNode, node(X, A1)).

cannot_hold(ID, PackageNode) :-
  attr("variant_value", node(X, A1), Variant, Value),
  condition_with_concrete_variant(ID, A1, Variant),
  not condition_requirement(ID, "concrete_variant_request", A1, Variant, Value),
  condition_nodes(PackageNode, node(X, A1)).

condition_holds(ConditionID, node(X, Package))
  :- pkg_fact(Package, condition_trigger(ConditionID, TriggerID)),
     trigger_condition_holds(TriggerID, node(X, Package)).

trigger_and_effect(Package, ID, TriggerID, EffectID)
  :- pkg_fact(Package, condition_trigger(ID, TriggerID)),
     pkg_fact(Package, condition_effect(ID, EffectID)).

trigger_and_effect(Package, TriggerID, EffectID) :- trigger_and_effect(Package, ID, TriggerID, EffectID).

% condition_holds(ID, node(ID, Package)) implies all imposed_constraints, unless do_not_impose(ID, node(ID, Package))
% is derived. This allows imposed constraints to be canceled in special cases.

% Effects of direct conditions hold if the trigger holds
impose(EffectID, node(X, Package))
  :- not is_a_subcondition(ConditionID),
     trigger_and_effect(Package, ConditionID, TriggerID, EffectID),
     trigger_requestor_node(TriggerID, node(X, Package)),
     trigger_condition_holds(TriggerID, node(X, Package)),
     not do_not_impose(EffectID, node(X, Package)).

% Effects of subconditions hold if the trigger holds and the primary condition holds.
% subcondition_effect_at binds EffectID and the primary ConditionID from the trigger side
% alone; it is empty when there are no subconditions.
subcondition_effect_at(EffectID, ConditionID, node(X, Package))
  :- trigger_condition_holds(TriggerID, node(X, Package)),
     trigger_requestor_node(TriggerID, node(X, Package)),
     trigger_and_effect(Package, SubconditionID, TriggerID, EffectID),
     subcondition(SubconditionID, ConditionID).

% subcondition_effect_at projected on its node and on its condition id; both empty when the
% package has no subconditions. Used as guards on the impose rule below.
subcondition_effect_at_node(node(X, Package)) :- subcondition_effect_at(_, _, node(X, Package)).
subcondition_effect_at_cond(ConditionID)      :- subcondition_effect_at(_, ConditionID, _).

impose(EffectID, node(X, Package))
  :- subcondition_effect_at(EffectID, ConditionID, node(X, Package)),
     subcondition_effect_at_node(node(X, Package)),
     subcondition_effect_at_cond(ConditionID),
     condition_holds(ConditionID, ConditionNode),
     condition_set(ConditionNode, node(X, Package)),
     not do_not_impose(EffectID, node(X, Package)).

imposed_packages(ID, A1) :- imposed_constraint(ID, _, A1).
imposed_packages(ID, A1) :- imposed_constraint(ID, _, A1, _).
imposed_packages(ID, A1) :- imposed_constraint(ID, _, A1, _, _).
imposed_packages(ID, A1) :- imposed_constraint(ID, _, A1, _, _, _).
imposed_packages(ID, A1) :- imposed_constraint(ID, "depends_on", _, A1, _).

imposed_nodes(node(ID, Package), node(X, A1))
  :- condition_set(node(ID, Package), node(X, A1)),
     % We don't want to add build requirements to imposed nodes, to avoid
     % unsat problems when we deal with self-dependencies: gcc@14 %gcc@10
     not self_build_requirement(node(ID, Package), node(X, A1)).

self_build_requirement(node(X, Package), node(Y, Package)) :- build_requirement(node(X, Package), node(Y, Package)).

imposed_nodes(PackageNode, node(X, A1))
  :- imposed_packages(ConditionID, A1),
     condition_set(PackageNode, node(X, A1)),
     attr("hash", PackageNode, ConditionID).

:- imposed_packages(ID, A1), impose(ID, PackageNode), not has_condition_set_node(PackageNode, A1).
:- imposed_packages(ID, A1), impose(ID, PackageNode), not has_imposed_node(PackageNode, A1).

% A1-keyed existence projections of imposed_constraint by arity. Lets gringo prune the
% attr-imposing rules below by package before the impose() fan-out (the full
% imposed_constraint tuple is only retrievable after ID is bound by impose).
imposed_constraint_pkg0(A1) :- imposed_constraint(_, _, A1).
imposed_constraint_pkg1(A1) :- imposed_constraint(_, _, A1, _).
imposed_constraint_pkg2(A1) :- imposed_constraint(_, _, A1, _, _).
imposed_constraint_pkg3(A1) :- imposed_constraint(_, _, A1, _, _, _).

% Conditions that hold impose may impose constraints on other specs
attr(Name, node(X, A1))             :- impose(ID, PackageNode), imposed_constraint(ID, Name, A1),             imposed_nodes(PackageNode, node(X, A1)), imposed_constraint_pkg0(A1).
attr(Name, node(X, A1), A2)         :- impose(ID, PackageNode), imposed_constraint(ID, Name, A1, A2),         imposed_nodes(PackageNode, node(X, A1)), not node_attributes_with_custom_rules(Name), imposed_constraint_pkg1(A1).
attr(Name, node(X, A1), A2, A3)     :- impose(ID, PackageNode), imposed_constraint(ID, Name, A1, A2, A3),     imposed_nodes(PackageNode, node(X, A1)), not node_attributes_with_custom_rules(Name), imposed_constraint_pkg2(A1).
attr(Name, node(X, A1), A2, A3, A4) :- impose(ID, PackageNode), imposed_constraint(ID, Name, A1, A2, A3, A4), imposed_nodes(PackageNode, node(X, A1)), imposed_constraint_pkg3(A1).

% Provider set is relevant only for literals, since it's the only place where `^[virtuals=foo] bar`
% might appear in the HEAD of a rule
1 {
  attr("provider_set", node(0..MaxProvider-1, Provider), node(0..MaxVirtual-1, Virtual)):
  max_dupes(Provider, MaxProvider), max_dupes(Virtual, MaxVirtual)
} 1
  :- solve_literal(TriggerID),
     trigger_and_effect(_, TriggerID, EffectID),
     impose(EffectID, _),
     imposed_constraint(EffectID, "provider_set", Provider, Virtual).

provider(ProviderNode, VirtualNode) :- attr("provider_set", ProviderNode, VirtualNode).

% Here we can't use the condition set because it's a recursive definition, that doesn't define the
% node index, and leads to unsatisfiability. Hence we say that one and only one node index must
% satisfy the dependency.
1 { attr("depends_on", node(X, A1), node(0..Y-1, A2), A3) : max_dupes(A2, Y) } 1
  :- impose(ID, node(X, A1)),
     imposed_constraint(ID, "depends_on", A1, A2, A3).

% depends_on imposed constraints projected on the condition id and on the parent package
% A1. Used as guards on the cross-edge depends_on rule below.
imposed_constraint_depends_on_id(ID)  :- imposed_constraint(ID, "depends_on", _, _, _).
imposed_constraint_depends_on_pkg(A1) :- imposed_constraint(_, "depends_on", A1, _, _).

% The rule below accounts for expressions like:
%
% root ^dep %compiler
%
% where "compiler" is a dependency of "dep", but is enforced by a condition imposed by "root"
1 { attr("depends_on", node(A1_DUPE_ID, A1), node(0..Y-1, A2), A3) : max_dupes(A2, Y) } 1
  :- impose(ID, RootNode),
     imposed_constraint_depends_on_id(ID),
     unification_set("root", RootNode),
     condition_set(RootNode, node(A1_DUPE_ID, A1)),
     imposed_constraint_depends_on_pkg(A1),
     not self_build_requirement(RootNode, node(A1_DUPE_ID, A1)),
     imposed_constraint(ID, "depends_on", A1, A2, A3).

:- attr("direct_dependency", ParentNode, node_requirement("virtual_on_incoming_edges", ChildPkg, Virtual)),
   not has_virtual_on_edge_to(ParentNode, ChildPkg, Virtual).

% If the parent is built, then we have a build_requirement on another node. For concrete nodes,
% we don't since we are trimming their build dependencies.

% Concrete nodes
:- attr("direct_dependency", ParentNode, node_requirement("node", BuildDependency)),
   concrete_build_requirement(ParentNode, BuildDependency),
   concrete(ParentNode),
   not has_concrete_build_dep(ParentNode, BuildDependency).

:- attr("direct_dependency", ParentNode, node_requirement("node_version_satisfies", BuildDependency, Constraint)),
   concrete_build_requirement(ParentNode, BuildDependency),
   attr("concrete_build_dependency", ParentNode, BuildDependency, BuildDependencyHash),
   not hash_attr(BuildDependencyHash, "node_version_satisfies", BuildDependency, Constraint).

:- attr("direct_dependency", ParentNode, node_requirement("provider_set", BuildDependency, Virtual)),
   concrete_build_requirement(ParentNode, BuildDependency),
   attr("concrete_build_dependency", ParentNode, BuildDependency, BuildDependencyHash),
   not attr("virtual_on_build_edge", ParentNode, BuildDependency, Virtual).

% Give a penalty if reuse introduces a node compiled with a compiler that is not used otherwise.
% The only exception is if the current node is a compiler itself.
compiler_from_reuse(Hash, DependencyPackage) :-
  attr("concrete_build_dependency", ParentNode, DependencyPackage, Hash),
  attr("virtual_on_build_edge", ParentNode, DependencyPackage, Virtual),
  not node_has_any_compiler(ParentNode),
  language(Virtual).

compiler_penalty_from_reuse(Hash) :-
  compiler_from_reuse(Hash, DependencyPackage),
  not pkg_has_any_compiler(DependencyPackage),
  % We don't want to give penalties if we're just installing binaries
  will_build_packages().

compiler_penalty_from_reuse(Hash) :-
  compiler_from_reuse(Hash, DependencyPackage),
  not 1 { attr("hash", node(X, DependencyPackage), Hash) : node_compiler(_, node(X, DependencyPackage)) },
  % We don't want to give penalties if we're just installing binaries
  will_build_packages().


error(100, "Cannot satisfy the request on {0} to have {1}={2}", BuildDependency, Variant, Value)
:- attr("direct_dependency", ParentNode, node_requirement("variant_set", BuildDependency, Variant, Value)),
   concrete_build_requirement(ParentNode, BuildDependency),
   attr("concrete_build_dependency", ParentNode, BuildDependency, BuildDependencyHash),
   not hash_attr(BuildDependencyHash, "variant_value", BuildDependency, Variant, Value).

error(100, "Cannot satisfy the request on {0} to have {1}:={2}", BuildDependency, Variant, Value)
:- attr("direct_dependency", ParentNode, node_requirement("concrete_variant_set", BuildDependency, Variant, Value, _)),
   concrete_build_requirement(ParentNode, BuildDependency),
   attr("concrete_build_dependency", ParentNode, BuildDependency, BuildDependencyHash),
   not hash_attr(BuildDependencyHash, "variant_value", BuildDependency, Variant, Value).

error(100, "The variant {1} in package {0} specified as := has the extra value {2}", BuildDependency, Variant, Value)
:- attr("direct_dependency", ParentNode, node_requirement("concrete_variant_set", BuildDependency, Variant, _, Origin)),
   concrete_build_requirement(ParentNode, BuildDependency),
   attr("concrete_build_dependency", ParentNode, BuildDependency, BuildDependencyHash),
   hash_attr(BuildDependencyHash, "variant_value", BuildDependency, Variant, Value),
   not attr("direct_dependency", ParentNode, node_requirement("concrete_variant_set", BuildDependency, Variant, Value, Origin)).

error(100, "Cannot satisfy the request on {0} to have {1}={2}", BuildDependency, FlagType, Flag)
:- attr("direct_dependency", ParentNode, node_requirement("node_flag_set", BuildDependency, node_flag(FlagType, Flag, _, _))),
   concrete_build_requirement(ParentNode, BuildDependency),
   attr("concrete_build_dependency", ParentNode, BuildDependency, BuildDependencyHash),
   not hash_imposes_node_flag(BuildDependencyHash, BuildDependency, FlagType, Flag).

error(100, "Cannot satisfy the request on {0} to have the target set to {1}", BuildDependency, Target)
:- attr("direct_dependency", ParentNode, node_requirement("node_target_set", BuildDependency, Target)),
   concrete_build_requirement(ParentNode, BuildDependency),
   attr("concrete_build_dependency", ParentNode, BuildDependency, BuildDependencyHash),
   not hash_attr(BuildDependencyHash, "node_target", BuildDependency, Target).

error(100, "Cannot satisfy the request on {0} to have the os set to {1}", BuildDependency, NodeOS)
:- attr("direct_dependency", ParentNode, node_requirement("node_os_set", BuildDependency, NodeOS)),
   concrete_build_requirement(ParentNode, BuildDependency),
   attr("concrete_build_dependency", ParentNode, BuildDependency, BuildDependencyHash),
   not hash_attr(BuildDependencyHash, "node_os", BuildDependency, NodeOS).

error(100, "Cannot satisfy the request on {0} to have the platform set to {1}", BuildDependency, Platform)
:- attr("direct_dependency", ParentNode, node_requirement("node_platform_set", BuildDependency, Platform)),
   concrete_build_requirement(ParentNode, BuildDependency),
   attr("concrete_build_dependency", ParentNode, BuildDependency, BuildDependencyHash),
   not hash_attr(BuildDependencyHash, "node_platform", BuildDependency, Platform).

error(100, "Cannot satisfy the request on {0} to have the following hash {1}", BuildDependency, BuildHash)
:- attr("direct_dependency", ParentNode, node_requirement("node_target_set", BuildDependency, Target)),
   concrete_build_requirement(ParentNode, BuildDependency),
   attr("concrete_build_dependency", ParentNode, BuildDependency, BuildDependencyHash),
   attr("direct_dependency", ParentNode, node_requirement("hash", BuildDependency, BuildHash)),
   BuildHash != BuildDependencyHash.

% Asking for gcc@10 %gcc@9 shouldn't give us back an external gcc@10, just because of the hack
% we have on externals
:- attr("direct_dependency", node(X, Parent), node_requirement("node", BuildDependency)),
   Parent == BuildDependency,
   external(node(X, Parent)).

% If a virtual is needed only to build a package, its provider can be considered a build requirement
1 { virtual_build_requirement(ParentNode, node(0..Y-1, Virtual)) : max_dupes(Virtual, Y) } 1
  :- attr("dependency_holds", ParentNode, Virtual, "build"),
     not attr("dependency_holds", ParentNode, Virtual,"link"),
     not attr("dependency_holds", ParentNode, Virtual,"run"),
     virtual(Virtual).

% The virtual build dependency must be on the correct duplicate
:- virtual_build_requirement(ParentNode, node(X, Virtual)),
   provider(ProviderNode, node(X, Virtual)),
   not depends_on(ParentNode, ProviderNode).

attr("virtual_node", VirtualNode)  :- virtual_build_requirement(ParentNode, VirtualNode).
build_requirement(ParentNode, ProviderNode)  :-
  virtual_build_requirement(ParentNode, VirtualNode),
  provider(ProviderNode, VirtualNode),
  not attr("depends_on", ParentNode, ProviderNode, "link"),
  not attr("depends_on", ParentNode, ProviderNode, "run"),
  attr("depends_on", ParentNode, ProviderNode, "build").

attr("depends_on",  node(X, Parent), node(Y, BuildDependency), "build") :- build_requirement(node(X, Parent), node(Y, BuildDependency)).

% For a spec like `hdf5 %cxx=gcc` we need to ensure that
% 1. gcc is a provider for cxx
% 2. hdf5 depends on that provider for cxx
1 { attr("provider_set", node(X, BuildDependency), node(0..Y-1, Virtual)) : max_dupes(Virtual, Y) } 1 :-
  attr("direct_dependency", ParentNode, node_requirement("provider_set", BuildDependency, Virtual)),
  direct_dependency(ParentNode, node(X, BuildDependency)).

error(10, "{0} cannot have a dependency on {1}", Package, Virtual)
  :- attr("direct_dependency", node(ID, Package), node_requirement("provider_set", BuildDependency, Virtual)),
     direct_dependency(node(ID, Package), node(X, BuildDependency)),
     not attr("virtual_on_edge", node(ID, Package), node(X, BuildDependency), Virtual).

% For a spec like `hdf5 %cxx` we need to ensure that the virtual is needed on a direct edge
error(10, "{0} cannot have a dependency on {1}", Package, Virtual)
  :- attr("direct_dependency", node(ID, Package), node_requirement("virtual_node", Virtual)),
     not attr("uses_virtual", node(ID, Package), Virtual).

% Reconstruct virtual dependencies for reused specs
attr("virtual_on_edge", node(X, A1), node(Y, A2), Virtual)
  :- impose(ID, node(X, A1)),
     depends_on(node(X, A1), node(Y, A2)),
     imposed_constraint(ID, "virtual_on_edge", A1, A2, Virtual),
     concrete(node(X, A1)).

virtual_condition_holds(node(Y, A2), Virtual)
  :- impose(ID, node(X, A1)),
     attr("virtual_on_edge", node(X, A1), node(Y, A2), Virtual),
     concrete(node(X, A1)).

% A node uses a virtual on one of its edges, including the build-only edges of reused specs
attr("uses_virtual", PackageNode, Virtual) :-
  attr("virtual_on_edge", PackageNode, _, Virtual).

% Reused specs don't track a real edge to build-only deps
attr("uses_virtual", PackageNode, Virtual) :-
  attr("virtual_on_build_edge", PackageNode, _, Virtual).

% we cannot have additional variant values when we are working with concrete specs
:- attr("node", node(ID, Package)),
   attr("hash", node(ID, Package), Hash),
   attr("variant_value", node(ID, Package), Variant, Value),
   not imposed_constraint(Hash, "variant_value", Package, Variant, Value).

% we cannot have additional flag values when we are working with concrete specs
:- attr("node", node(ID, Package)),
   attr("hash", node(ID, Package), Hash),
   attr("node_flag", node(ID, Package), node_flag(FlagType, Flag, _, _)),
   not hash_imposes_node_flag(Hash, Package, FlagType, Flag).

% we cannot have two nodes with the same hash
:- attr("hash", PackageNode1, Hash), attr("hash", PackageNode2, Hash), PackageNode1 < PackageNode2.

#defined condition/1.
#defined subcondition/2.
#defined condition_requirement/3.
#defined condition_requirement/4.
#defined condition_requirement/5.
#defined condition_requirement/6.
#defined imposed_constraint/3.
#defined imposed_constraint/4.
#defined imposed_constraint/5.
#defined imposed_constraint/6.

%-----------------------------------------------------------------------------
% Concrete specs
%-----------------------------------------------------------------------------

% if a package is assigned a hash, it's concrete.
concrete(PackageNode) :- attr("hash", PackageNode, _), attr("node", PackageNode).

:- concrete(PackageNode),
   depends_on(PackageNode, DependencyNode),
   not concrete(DependencyNode),
   not any_splice_holds_for(DependencyNode).

%-----------------------------------------------------------------------------
% Dependency semantics
%-----------------------------------------------------------------------------
% Dependencies of any type imply that one package "depends on" another
depends_on(PackageNode, DependencyNode) :- attr("depends_on", PackageNode, DependencyNode, _).

% Dependencies of concrete specs don't need to be resolved -- they arise from the concrete specs themselves.
do_not_impose(EffectID, node(X, Package)) :-
     trigger_and_effect(Package, _, TriggerID, EffectID),
     trigger_condition_holds(TriggerID, node(X, Package)),
     imposed_constraint(EffectID, "dependency_holds", Package, _, _),
     concrete(node(X, Package)).

% If a dependency holds on a package node, there must be one and only one dependency node satisfying it
1 { attr("depends_on", PackageNode, node(0..Y-1, Dependency), Type) : max_dupes(Dependency, Y) } 1
  :- attr("dependency_holds", PackageNode, Dependency, Type),
     not virtual(Dependency).

% all nodes in the graph must be reachable from some root, or from a disconnected node
needed(PackageNode) :- attr("root", PackageNode).
needed(PackageNode) :- disconnected_node(PackageNode).
needed(ChildNode) :- edge_needed(ParentNode, ChildNode).

edge_needed(ParentNode, node(X, Child)) :- depends_on(ParentNode, node(X, Child)), runtime(Child).
edge_needed(ParentNode, ChildNode)      :- depends_on(ParentNode, ChildNode)     , concrete(ParentNode).

edge_needed(ParentNode, node(X, Child)) :-
   depends_on(ParentNode, node(X, Child)),
   build(ParentNode),
   attr("dependency_holds", ParentNode, Child, _).

virtual_edge_needed(ParentNode, ChildNode, node(X, Virtual)) :-
   build(ParentNode),
   attr("virtual_on_edge", ParentNode, ChildNode, Virtual),
   provider(ChildNode, node(X, Virtual)).

virtual_edge_needed(ParentNode, ChildNode, node(X, Virtual)) :-
   concrete(ParentNode),
   concrete(ChildNode),
   provider(ChildNode, node(X, Virtual)),
   attr("virtual_on_edge", ParentNode, ChildNode, Virtual).

virtual_edge_needed(ParentNode, ChildNode, node(X, Virtual)) :-
   concrete(ParentNode),
   abi_splice_conditions_hold(_, ChildNode, _, _),
   provider(ChildNode, node(X, Virtual)),
   attr("virtual_on_edge", ParentNode, ChildNode, Virtual).


edge_needed(ParentNode, ChildNode)      :- virtual_edge_needed(ParentNode, ChildNode, _).
provider_needed(ChildNode, VirtualNode) :- virtual_edge_needed(_, ChildNode, VirtualNode).
provider_needed(ChildNode, VirtualNode) :- attr("virtual_root", VirtualNode), provider(ChildNode, VirtualNode).
provider_needed(ChildNode, VirtualNode) :- disconnected_node(VirtualNode), provider(ChildNode, VirtualNode).

error(10, "'{0}' is not a valid dependency for any package in the DAG", Package)
  :- attr("node", node(ID, Package)),
     not needed(node(ID, Package)).

:- depends_on(ParentNode, ChildNode),
   not edge_needed(ParentNode, ChildNode),
   build(ParentNode).

:- provider(PackageNode, VirtualNode),
   not provider_needed(PackageNode, VirtualNode),
   not attr("virtual_root", VirtualNode).


% Extensions depending on each other must all extend the same node (e.g. all Python packages
% depending on each other must depend on the same Python interpreter)
error(100, "{0} and {1} must depend on the same {2}", ExtensionParent, ExtensionChild, ExtendeePackage)
  :- depends_on(ExtensionParent, ExtensionChild),
     attr("extends", ExtensionParent, ExtendeePackage),
     depends_on(ExtensionParent, node(X, ExtendeePackage)),
     depends_on(ExtensionChild,  node(Y, ExtendeePackage)),
     X != Y.


%-----------------------------------------------------------------------------
% Conflicts
%-----------------------------------------------------------------------------

% Most conflicts are internal to the same package
conflict_is_cross_package(Package, TriggerID) :-
   pkg_fact(Package, conflict(TriggerID, _, _)),
   pkg_fact(TriggerPackage, condition_trigger(TriggerID, _)),
   TriggerPackage != Package.

conflict_internal(Package, TriggerID, ConstraintID, Msg) :-
   pkg_fact(Package, conflict(TriggerID, ConstraintID, Msg)),
   not conflict_is_cross_package(Package, TriggerID).

% Case 1: conflict is within the same package
error(1, Msg) :-
   conflict_internal(Package, TriggerID, ConstraintID, Msg),
   condition_holds(TriggerID, node(ID, Package)),
   condition_holds(ConstraintID, node(ID, Package)),
   build(node(ID, Package)).  % ignore conflicts for installed packages

% Case 2: Cross-package conflicts (Rare case - slower)
error(1, Msg) :-
   build(node(ID, Package)),
   conflict_is_cross_package(Package, TriggerID),
   pkg_fact(Package, conflict(TriggerID, ConstraintID, Msg)),
   condition_holds(TriggerID, node(ID1, TriggerPackage)),
   condition_holds(ConstraintID, node(ID, Package)),
   unification_set(X, node(ID, Package)),
   unification_set(X, node(ID1, TriggerPackage)).

%-----------------------------------------------------------------------------
% Virtual dependencies
%-----------------------------------------------------------------------------

% Package provides to this client at least one virtual from those that need to be provided together
node_uses_provider_with_constraints(ClientNode, node(X, Package), ID, SetID) :-
  condition_holds(ID, node(X, Package)),
  pkg_fact(Package, provided_together(ID, SetID, V)),
  attr("virtual_on_edge", ClientNode, node(X, Package), V).

% This error is triggered if the package provides some but not all required virtuals from
% the set that needs to be provided together
error(100, "Package '{0}' needs to also provide '{1}' (provided_together constraint)", Package, Virtual)
:- node_uses_provider_with_constraints(ClientNode, node(X, Package), ID, SetID),
   pkg_fact(Package, provided_together(ID, SetID, Virtual)),
   node_depends_on_virtual(ClientNode, Virtual),
   not attr("virtual_on_edge", ClientNode, node(X, Package), Virtual).

% if a package depends on a virtual, it's not external and we have a
% provider for that virtual then it depends on the provider
node_depends_on_virtual(PackageNode, Virtual, Type)
  :- attr("dependency_holds", PackageNode, Virtual, Type),
     virtual(Virtual),
     Type != "test" : language(Virtual).

% Tests are compiled when the package is built, so a language needed by tests is a "build"
% dependency. The rules on compilers, e.g. to inject the compiler wrapper, rely on this type.
node_depends_on_virtual(PackageNode, Language, "build")
  :- attr("dependency_holds", PackageNode, Language, "test"),
     language(Language).

node_depends_on_virtual(PackageNode, Virtual) :- node_depends_on_virtual(PackageNode, Virtual, Type).
virtual_is_needed(Virtual) :- node_depends_on_virtual(PackageNode, Virtual).

1 { virtual_on_edge(PackageNode, ProviderNode, node(VirtualID, Virtual), Type) : provider(ProviderNode, node(VirtualID, Virtual)) } 1
  :- node_depends_on_virtual(PackageNode, Virtual, Type).

% A package that depends on a virtual with type ("build", "link") cannot have two providers
% (one for the "build" and one for the "link")
:- node_depends_on_virtual(PackageNode, Virtual), M = #count { VirtualID : virtual_on_edge(PackageNode, ProviderNode, node(VirtualID, Virtual), _) }, M > 1.


attr("virtual_on_edge", PackageNode, ProviderNode, Virtual) :- virtual_on_edge(PackageNode, ProviderNode, node(_, Virtual), _).
attr("depends_on", PackageNode, ProviderNode, Type) :- virtual_on_edge(PackageNode, ProviderNode, _, Type).

% If a virtual node is in the answer set, it must be either a virtual root,
% or used somewhere
:- attr("virtual_node", node(_, Virtual)),
   not virtual_has_incoming_edges(Virtual),
   not virtual_is_a_root(Virtual).

attr("virtual_on_incoming_edges", ProviderNode, Virtual)
  :- attr("virtual_on_edge", _, ProviderNode, Virtual).

% This is needed to allow requirement on virtuals,
% when a virtual root is requested
attr("virtual_on_incoming_edges", ProviderNode, Virtual)
  :- attr("virtual_root", node(min_dupe_id, Virtual)),
     attr("root", ProviderNode),
     provider(ProviderNode, node(min_dupe_id, Virtual)).

% If a virtual is needed on an edge, at least one virtual node must exist
:- virtual_is_needed(Virtual), not 1 { attr("virtual_node", node(0..X-1, Virtual)) : max_dupes(Virtual, X) }.

% If there's a virtual node, we must select one and only one provider.
% The provider must be selected among the possible providers.

error(100, "'{0}' cannot be a provider for the '{1}' virtual", Package, Virtual)
  :-  attr("provider_set", node(X, Package), node(Y, Virtual)),
      not virtual_condition_holds( node(X, Package), Virtual).

error(100, "Cannot find valid provider for virtual {0}", Virtual)
  :- attr("virtual_node", node(X, Virtual)),
     not has_provider(node(X, Virtual)).

multiple_providers(VirtualNode) :- has_provider(VirtualNode), 2 { provider(P, VirtualNode) }.

error(100, "Multiple providers are required for the same '{0}' virtual", Virtual)
  :- attr("virtual_node", node(X, Virtual)),
     multiple_providers(node(X, Virtual)).

% virtual roots imply virtual nodes, and that one provider is a root
attr("virtual_node", VirtualNode) :- attr("virtual_root", VirtualNode).

% If we asked for a virtual root and we have a provider for that,
% then the provider is the root package.
attr("root", PackageNode) :- attr("virtual_root", VirtualNode), provider(PackageNode, VirtualNode).

% The provider is selected among the nodes for which the virtual condition holds
1 { provider(PackageNode, node(X, Virtual)) :
    attr("node", PackageNode), virtual_condition_holds(PackageNode, Virtual) }
  :- attr("virtual_node", node(X, Virtual)).

% The provider provides the virtual if some provider condition holds.
virtual_condition_holds(node(ProviderID, Provider), Virtual) :- virtual_condition_holds(ID, node(ProviderID, Provider), Virtual).
virtual_condition_holds(ID, node(ProviderID, Provider), Virtual) :-
   pkg_fact(Provider, provider_condition(ID, Virtual)),
   condition_holds(ID, node(ProviderID, Provider)),
   virtual(Virtual).

% If a "provider" condition holds, but this package is not a provider, do not impose the "provider" condition
do_not_impose(EffectID, node(X, Package))
  :- virtual_condition_holds(ID, node(X, Package), Virtual),
     pkg_fact(Package, condition_effect(ID, EffectID)),
     not is_provider_of_virtual(node(X, Package), Virtual).

% Penalize the fact that a root could provide the virtual, but is not the provider
provider_not_among_roots(ProviderNode, Virtual)
  :- provider(ProviderNode, node(min_dupe_id, Virtual)),
     virtual_condition_holds(_, PossibleProvider, Virtual),
     PossibleProvider != ProviderNode,
     explicitly_requested_root(PossibleProvider),
     not self_build_requirement(PossibleProvider, ProviderNode),
     not explicitly_requested_root(ProviderNode),
     not language(Virtual).

% A package cannot be the actual provider for a virtual if it does not
% fulfill the conditions to provide that virtual
:- provider(PackageNode, node(VirtualID, Virtual)),
   not virtual_condition_holds(PackageNode, Virtual).

#defined provided_together/3.

%-----------------------------------------------------------------------------
% Virtual dependency weights
%-----------------------------------------------------------------------------

% Any configured provider has a weight based on index in the preference list
provider_weight(node(ProviderID, Provider), node(VirtualID, Virtual), Weight)
  :- provider(node(ProviderID, Provider), node(VirtualID, Virtual)),
     provider_weight_from_config(Virtual, Provider, Weight).

% Any non-configured provider has a default weight of 100
provider_weight(node(ProviderID, Provider), node(VirtualID, Virtual), 100)
  :- provider(node(ProviderID, Provider), node(VirtualID, Virtual)),
     not has_provider_weight_config(Virtual, Provider).

% do not warn if generated program contains none of these.
#defined virtual/1.
#defined buildable_false/1.
#defined provider_weight_from_config/3.

%-----------------------------------------------------------------------------
% External semantics
%-----------------------------------------------------------------------------

external(PackageNode) :- attr("external", PackageNode).

% if a package is not buildable, only concrete specs are allowed
error(1000, "Cannot build {0}, since it is configured `buildable:false` and no externals satisfy the request", Package)
  :- buildable_false(Package),
     attr("node", node(ID, Package)),
     build(node(ID, Package)).

% Account for compiler annotation on externals
:- not attr("root", ExternalNode),
   attr("external_build_requirement", ExternalNode, node_requirement("node", Compiler)),
   not pkg_has_any_compiler(Compiler).

1 { attr("node_version_satisfies", node(X, Compiler), Constraint) : node_compiler(_, node(X, Compiler)) }
  :- not attr("root", ExternalNode),
     attr("external_build_requirement", ExternalNode, node_requirement("node", Compiler)),
     attr("external_build_requirement", ExternalNode, node_requirement("node_version_satisfies", Compiler, Constraint)).

%-----------------------------------------------------------------------------
% Config required semantics
%-----------------------------------------------------------------------------

package_in_dag(Node) :- attr("node", Node).
package_in_dag(Node) :- attr("virtual_node", Node).
package_in_dag(Node) :- attr("reused_virtual_node", Node).

reused_provider(node(CompilerHash, CompilerName), node(CompilerHash, Virtual)) :-
   language(Virtual),
   attr("hash", PackageNode, Hash),
   attr("concrete_build_dependency", PackageNode, CompilerName, CompilerHash),
   attr("virtual_on_build_edge", PackageNode, CompilerName, Virtual).

attr("reused_virtual_node", VirtualNode) :- reused_provider(_, VirtualNode).

trigger_node(ID, node(PackageID, Package), node(VirtualID, Virtual)) :- pkg_fact(Virtual, trigger_id(ID)), reused_provider(node(PackageID, Package), node(VirtualID, Virtual)).


activate_requirement(node(ID, Package), X) :-
  package_in_dag(node(ID, Package)),
  requirement_group(Package, X),
  not has_requirement_conditional(Package, X).

activate_requirement(node(ID, Package), X) :-
  package_in_dag(node(ID, Package)),
  requirement_group(Package, X),
  condition_holds(Y, node(ID, Package)),
  requirement_conditional(Package, X, Y).

activate_requirement(node(ID, Package), X) :-
  package_in_dag(node(ID, Package)),
  package_in_dag(node(CID, ConditionPackage)),
  requirement_group(Package, X),
  pkg_fact(ConditionPackage, condition(Y)),
  related(node(CID, ConditionPackage), node(ID, Package)),
  condition_holds(Y, node(CID, ConditionPackage)),
  requirement_conditional(Package, X, Y),
  ConditionPackage != Package.

requirement_group_satisfied(node(ID, Package), GroupID) :-
  1 { requirement_is_met(GroupID, ConditionID, node(ID, Package)) } 1,
  requirement_policy(Package, GroupID, "one_of"),
  activate_requirement(node(ID, Package), GroupID),
  requirement_group(Package, GroupID).

requirement_weight(node(ID, Package), Group, W) :-
  condition_holds(Y, node(ID, Package)),
  requirement_has_weight(Y, W),
  requirement_group_member(Y, Package, Group),
  requirement_policy(Package, Group, "one_of"),
  requirement_group_satisfied(node(ID, Package), Group).

 { attr("direct_dependency", node(ID, Package), BuildRequirement) : condition_requirement(TriggerID, "direct_dependency", Package, BuildRequirement) } :-
  pkg_fact(Package, condition_trigger(ConditionID, TriggerID)),
  requirement_group_member(ConditionID, Package, Group),
  activate_requirement(node(ID, Package), Group),
  requirement_group(Package, Group).

requirement_group_satisfied(node(ID, Package), GroupID) :-
  1 { requirement_is_met(GroupID, ConditionID, node(ID, Package)) } ,
  requirement_policy(Package, GroupID, "any_of"),
  activate_requirement(node(ID, Package), GroupID),
  requirement_group(Package, GroupID).

% Derive a fact to represent that the entire requirement, including possible subconditions, is met
requirement_is_met(GroupID, ConditionID, node(X, Package)) :-
  requirement_group_member(ConditionID, Package, GroupID),
  condition_holds(ConditionID, node(X, Package)),
  not has_a_subcondition(ConditionID).

requirement_is_met(GroupID, ConditionID, node(X, Package)) :-
  requirement_group_member(ConditionID, Package, GroupID),
  condition_holds(ConditionID, node(X, Package)),
  impose(EffectID, node(X, Package)) : subcondition(SubconditionID, ConditionID), pkg_fact(Package, condition_effect(SubconditionID, EffectID)), condition_holds(SubconditionID, node(X, Package));
  subcondition(_, ConditionID).

{ do_not_impose(EffectID, node(X, Package)) } :-
  requirement_group_member(ConditionID, Package, GroupID),
  condition_holds(ConditionID, node(X, Package)),
  subcondition(SubconditionID, ConditionID),
  pkg_fact(Package, condition_effect(SubconditionID, EffectID)).

% clingo decided not to impose a condition for a subcondition that holds
exclude_requirement_weight(ConditionID, Package, GroupID) :-
  requirement_group_member(ConditionID, Package, GroupID),
  condition_holds(ConditionID, node(X, Package)),
  subcondition(SubconditionID, ConditionID),
  condition_holds(SubconditionID, node(X, Package)),
  do_not_impose(EffectID, node(X, Package)),
  pkg_fact(Package, condition_effect(SubconditionID, EffectID)).

% Do not impose requirements, if the conditional requirement is not active
do_not_impose(EffectID, node(ID, Package)) :-
  trigger_condition_holds(TriggerID, node(ID, Package)),
  pkg_fact(Package, condition_trigger(ConditionID, TriggerID)),
  pkg_fact(Package, condition_effect(ConditionID, EffectID)),
  requirement_group_member(ConditionID , Package, RequirementID),
  not activate_requirement(node(ID, Package), RequirementID).

do_not_impose(EffectID, node(Hash, Virtual)) :-
  trigger_condition_holds(TriggerID, node(Hash, Virtual)),
  pkg_fact(Virtual, condition_trigger(ConditionID, TriggerID)),
  pkg_fact(Virtual, condition_effect(ConditionID, EffectID)),
  requirement_group_member(ConditionID , Virtual, RequirementID),
  reused_provider(_, node(Hash, Virtual)),
  activate_requirement(node(Hash, Virtual), RequirementID).

% When we have a required provider, we need to ensure that the provider/2 facts respect
% the requirement. This is particularly important for packages that could provide multiple
% virtuals independently
required_provider(Provider, Virtual)
  :- requirement_group_member(ConditionID, Virtual, RequirementID),
     condition_holds(ConditionID, _),
     virtual(Virtual),
     pkg_fact(Virtual, condition_effect(ConditionID, EffectID)),
     imposed_constraint(EffectID, "node", Provider).

error(1, "Cannot use {1} for the {0} virtual, but that is required", Virtual, Provider) :-
   required_provider(Provider, Virtual),
   not any_reused_provider_for(Provider, Virtual),
   not any_provider_for(Provider, Virtual).

% TODO: the following choice rule allows the solver to add compiler
% flags if their only source is from a requirement. This is overly-specific
% and should use a more-generic approach like in https://github.com/spack/spack/pull/37180

{ attr("node_flag", node(ID, Package), NodeFlag) } :-
  requirement_group_member(ConditionID, Package, RequirementID),
  activate_requirement(node(ID, Package), RequirementID),
  pkg_fact(Package, condition_effect(ConditionID, EffectID)),
  imposed_constraint(EffectID, "node_flag_set", Package, NodeFlag).

{ attr("node_flag", node(ID, Package), NodeFlag) } :-
  requirement_group_member(ConditionID, Virtual, RequirementID),
  activate_requirement(node(VirtualID, Virtual), RequirementID),
  provider(node(ID, Package), VirtualNode),
  pkg_fact(Virtual, condition_effect(ConditionID, EffectID)),
  imposed_constraint(EffectID, "node_flag_set", Package, NodeFlag).

requirement_weight(node(ID, Package), Group, W) :-
  W = #min {
    Z : requirement_has_weight(Y, Z),
        condition_holds(Y, node(ID, Package)),
        requirement_group_member(Y, Package, Group),
        not exclude_requirement_weight(Y, Package, Group);
    % We need this to avoid an annoying warning during the solve
    %   concretize.lp:1151:5-11: info: tuple ignored:
    %   #sup@73
    10000
  },
  requirement_policy(Package, Group, "any_of"),
  requirement_group_satisfied(node(ID, Package), Group).

requirement_penalty(node(ID, Package), Group, W) :-
  requirement_weight(node(ID, Package), Group, W),
  not language(Package).

% A language virtual on an edge of PackageNode. The provider is projected out so the
% requirement_penalty rule below does not ground once per provider.
language_on_edge(PackageNode, node(ID, Language)) :-
  provider(ProviderNode, node(ID, Language)),
  attr("virtual_on_edge", PackageNode, ProviderNode, Language),
  language(Language).

requirement_penalty(PackageNode, Language, Group, W) :-
  requirement_weight(node(ID, Language), Group, W),
  language_on_edge(PackageNode, node(ID, Language)).

requirement_penalty(PackageNode, Language, Group, W) :-
  requirement_weight(node(CompilerHash, Language), Group, W),
  language(Language),
  reused_provider(node(CompilerHash, CompilerName), node(CompilerHash, Language)),
  attr("concrete_build_dependency", PackageNode, CompilerName, CompilerHash),
  attr("virtual_on_build_edge", PackageNode, CompilerName, Language).

error(60000, "cannot satisfy a requirement for package '{0}'.", Package) :-
  activate_requirement(node(ID, Package), X),
  requirement_group(Package, X),
  not has_requirement_message(Package, X),
  not requirement_group_satisfied(node(ID, Package), X).


error(50000, Message) :-
  activate_requirement(node(ID, Package), X),
  requirement_group(Package, X),
  requirement_message(Package, X, Message),
  not requirement_group_satisfied(node(ID, Package), X).


#defined requirement_group/2.
#defined requirement_conditional/3.
#defined requirement_message/3.
#defined requirement_group_member/3.
#defined requirement_has_weight/2.
#defined requirement_policy/3.

%-----------------------------------------------------------------------------
% Variant semantics
%-----------------------------------------------------------------------------
% Packages define potentially several definitions for each variant, and depending
% on their attributes, duplicate nodes for the same package may use different
% definitions. So the variant logic has several jobs:
% A. Associate a variant definition with a node, by VariantID
% B. Associate defaults and attributes (sticky, etc.) for the selected variant ID with the node.
% C. Once these rules are established for a node, select variant value(s) based on them.

% A: Selecting a variant definition

% Variant definitions come from package facts in two ways:
% 1. unconditional variants are always defined on all nodes for a given package
variant_definition(node(ID, Package), Name, VariantID) :-
  pkg_fact(Package, variant_definition(Name, VariantID)),
  attr("node", node(ID, Package)).

% 2. conditional variants are only defined if the conditions hold for the node
variant_definition(node(ID, Package), Name, VariantID) :-
  pkg_fact(Package, variant_condition(Name, VariantID, ConditionID)),
  condition_holds(ConditionID, node(ID, Package)).

% If there are any definitions for a variant on a node, the variant is "defined".
variant_defined(PackageNode, Name) :- variant_definition(PackageNode, Name, _).

% Solver must pick the variant definition with the highest id. When conditions hold
% for two or more variant definitions, this prefers the last one defined.
node_has_variant(PackageNode, Name, SelectedVariantID) :-
  SelectedVariantID = #max { VariantID : variant_definition(PackageNode, Name, VariantID) },
  variant_defined(PackageNode, Name).

% B: Associating applicable package rules with nodes

% The default value for a variant in a package is what is prescribed:
% 1. On the command line
% 2. In packages.yaml (if there's no command line settings)
% 3. In the package.py file (if there are no settings in packages.yaml and the command line)

% -- Associate the definition's default values with the node
% note that the package.py variant defaults are associated with a particular definition, but
% packages.yaml and CLI are associated with just the variant name.
% Also, settings specified on the CLI apply to all duplicates, but always have
% `min_dupe_id` as their node id.
variant_default_value(node(ID, Package), VariantName, Value) :-
  node_has_variant(node(ID, Package), VariantName, VariantID),
  pkg_fact(Package, variant_default_value_from_package_py(VariantID, Value)),
  not has_pkg_yaml_variant_default(Package, VariantName),
  not has_cli_variant_default(Package, VariantName).

variant_default_value(node(ID, Package), VariantName, Value) :-
  node_has_variant(node(ID, Package), VariantName, _),
  variant_default_value_from_packages_yaml(Package, VariantName, Value),
  not has_cli_variant_default(Package, VariantName).

variant_default_value(node(ID, Package), VariantName, Value) :-
    node_has_variant(node(ID, Package), VariantName, _),
    attr("variant_default_value_from_cli", node(min_dupe_id, Package), VariantName, Value).

% Penalty from the variant definition
possible_variant_penalty(VariantID, Value, Penalty) :- pkg_fact(Package, variant_penalty(VariantID, Value, Penalty)).

% Use a very high penalty for variant values that are not defined in the package,
% for instance those defined implicitly by a validator.
possible_variant_penalty(VariantID, Value, 100) :-
    pkg_fact(Package, variant_possible_value(VariantID, Value)),
    not has_variant_penalty_fact(Package, VariantID, Value).

variant_penalty(node(NodeID, Package), Variant, Value, Penalty) :-
    node_has_variant(node(NodeID, Package), Variant, VariantID),
    attr("variant_value", node(NodeID, Package), Variant, Value),
    possible_variant_penalty(VariantID, Value, Penalty),
    not variant_default_value(node(NodeID, Package), Variant, Value),
    % variants set explicitly from a directive don't count as non-default
    not attr("variant_set", node(NodeID, Package), Variant, Value),
    % variant values forced by propagation don't count as non-default
    not propagated_variant_value(node(NodeID, Package), Variant, Value).

% -- Associate the definition's possible values with the node
variant_possible_value(node(ID, Package), VariantName, Value) :-
  node_has_variant(node(ID, Package), VariantName, VariantID),
  pkg_fact(Package, variant_possible_value(VariantID, Value)).

variant_possible_value(node(ID, Package), VariantName, Value) :-
  node_has_variant(node(ID, Package), VariantName, VariantID),
  pkg_fact(Package, variant_penalty(VariantID, Value, _)).

variant_value_from_disjoint_sets(node(ID, Package), VariantName, Value1, Set1) :-
  node_has_variant(node(ID, Package), VariantName, VariantID),
  pkg_fact(Package, variant_value_from_disjoint_sets(VariantID, Value1, Set1)).

% -- Associate definition's arity with the node
variant_single_value(node(ID, Package), VariantName) :-
  node_has_variant(node(ID, Package), VariantName, VariantID),
  variant_type(VariantID, VariantType),
  VariantType != "multi".

% C: Determining variant values on each node

% if a variant is sticky, but not set, its value is the default value
attr("variant_value", node(ID, Package), Variant, Value) :-
  node_has_variant(node(ID, Package), Variant, VariantID),
  variant_default_value(node(ID, Package), Variant, Value),
  pkg_fact(Package, variant_sticky(VariantID)),
  not attr("variant_set", node(ID, Package), Variant),
  build(node(ID, Package)).

% we can choose variant values from all the possible values for the node
1 {
  attr("variant_value", PackageNode, Variant, Value) : variant_possible_value(PackageNode, Variant, Value)
} :-
  node_has_variant(PackageNode, Variant, _),
  build(PackageNode).

% variant_selected is only needed for reconstruction on the python side
attr("variant_selected", PackageNode, Variant, Value, VariantType, VariantID) :-
  attr("variant_value", PackageNode, Variant, Value),
  node_has_variant(PackageNode, Variant, VariantID),
  variant_type(VariantID, VariantType).

% a variant cannot be set if it is not a variant on the package
variant_set_but_missing(PackageNode, Variant)
  :- attr("variant_set", PackageNode, Variant),
     not pkg_has_variant(PackageNode, Variant),
     build(PackageNode).

variant_has_condition(Package, Variant) :- pkg_fact(Package, variant_condition(Variant, _, _)).

% e.g. "Cannot set variant 'java' for 'hdf5@1.8.19': Package hdf5 has variant 'java' when @1.10:"
error(100, "Cannot set variant '{0}' for '{1}@{2}': {3}", Variant, Package, Version, Reason)
  :- variant_set_but_missing(node(ID, Package), Variant),
     attr("version", node(ID, Package), Version),
     pkg_fact(Package, variant_condition(Variant, _, ConditionID)),
     condition_reason(ConditionID, Reason).

error(100, "Cannot set variant '{0}' for package '{1}' because the variant condition cannot be satisfied for the given spec", Variant, Package)
  :- variant_set_but_missing(node(ID, Package), Variant),
     not variant_has_condition(Package, Variant).

% a variant cannot take on a value if it is not a variant of the package
error(100, "Cannot set variant '{0}' for package '{1}' because the variant condition cannot be satisfied for the given spec", Variant, Package)
  :- attr("variant_value", node(ID, Package), Variant, _),
     not pkg_has_variant(node(ID, Package), Variant),
     not attr("variant_set", node(ID, Package), Variant),
     build(node(ID, Package)).

% at most one variant value for single-valued variants.
error(1000, "'{0}' requires conflicting variant values 'Spec({1}={2})' and 'Spec({1}={3})'", Package, Variant, Value1, Value2)
  :- attr("node", node(ID, Package)),
     node_has_variant(node(ID, Package), Variant, _),
     variant_single_value(node(ID, Package), Variant),
     attr("variant_value", node(ID, Package), Variant, Value1),
     attr("variant_value", node(ID, Package), Variant, Value2),
     Value1 < Value2,
     build(node(ID, Package)).

error(100, "No valid value for variant '{1}' of package '{0}'", Package, Variant)
  :- attr("node", node(ID, Package)),
     node_has_variant(node(ID, Package), Variant, _),
     build(node(ID, Package)),
     not node_has_variant_value(node(ID, Package), Variant).

% if a variant is set to anything, it is considered 'set'.
attr("variant_set", PackageNode, Variant) :- attr("variant_set", PackageNode, Variant, _).

% Setting a concrete variant implies setting a variant. The origin is the set of values requested,
% so that foo:=a,b in one place and foo:=c in another do not allow foo:=a,b,c
concrete_variant_value(PackageNode, Variant, Value, Origin) :- attr("concrete_variant_set", PackageNode, Variant, Value, Origin).

attr("variant_set", PackageNode, Variant, Value) :- attr("concrete_variant_set", PackageNode, Variant, Value, _).

% Extra variant values are not allowed, if the variant is concrete
variant_is_concrete(PackageNode, Variant, Origin) :- concrete_variant_value(PackageNode, Variant, _, Origin).

error(100, "The variant {0} in package {1} specified as := has the extra value {2}", Variant, PackageNode, Value)
:- variant_is_concrete(PackageNode, Variant, Origin),
   attr("variant_value", PackageNode, Variant, Value),
   not concrete_variant_value(PackageNode, Variant, Value, Origin).

% A variant cannot have a value that is not also a possible value
% This only applies to packages we need to build -- concrete packages may
% have been built w/different variants from older/different package versions.
error(10, "'Spec({1}={2})' is not a valid value for '{0}' variant '{1}'", Package, Variant, Value)
 :- attr("variant_value", node(ID, Package), Variant, Value),
    not variant_possible_value(node(ID, Package), Variant, Value),
    build(node(ID, Package)).

% Taking a conditional value imposes the condition attached to it.
% The condition should not be imposed on concrete packages.
do_not_impose(EffectID, node(ID, Package))
  :- pkg_fact(Package, conditional_value_condition(ConditionID)),
     pkg_fact(Package, condition_effect(ConditionID, EffectID)),
     concrete(node(ID, Package)).

% Some multi valued variants accept multiple values from disjoint sets. Ensure that we
% respect that constraint and we don't pick values from more than one set at once
error(100, "{0} variant '{1}' cannot have values '{2}' and '{3}' as they come from disjoint value sets", Package, Variant, Value1, Value2)
  :- attr("variant_value", node(ID, Package), Variant, Value1),
     attr("variant_value", node(ID, Package), Variant, Value2),
     variant_value_from_disjoint_sets(node(ID, Package), Variant, Value1, Set1),
     variant_value_from_disjoint_sets(node(ID, Package), Variant, Value2, Set2),
     Set1 < Set2, % see[1]
     build(node(ID, Package)).

% A value that is requested must be selected. If the node does not have the variant, the request is
% reported by the "Cannot set variant" errors above.
:- attr("variant_set", node(ID, Package), Variant, Value),
   not attr("variant_value", node(ID, Package), Variant, Value),
   pkg_has_variant(node(ID, Package), Variant),
   build(node(ID, Package)).

% The weight is higher than the one of the `buildable:false` error, so that a request no external
% satisfies is still reported by the latter.
error(5000, "'{0}' is already concrete, and does not satisfy 'Spec({1}={2})'", Package, Variant, Value)
  :- attr("variant_set", node(ID, Package), Variant, Value),
     not attr("variant_value", node(ID, Package), Variant, Value),
     concrete(node(ID, Package)).

% In a case with `variant("foo", when="+bar")` and a user request for +foo or ~foo,
% force +bar to be set too. This gives no penalty if `+bar` is not the default value, and
% optimizes a long chain of deductions that may cause clingo to hang.
attr("variant_set", node(ID, Package), AnotherVariant, AnotherValue)
  :- attr("variant_set", node(ID, Package), Variant, Value),
     attr("variant_selected", node(ID, Package), Variant, _, _, VariantID),
     pkg_fact(Package, variant_condition(Variant, VariantID, ConditionID)),
     pkg_fact(Package, condition_trigger(ConditionID, TriggerID)),
     condition_requirement(TriggerID,"variant_value",Package, AnotherVariant, AnotherValue),
     build(node(ID, Package)).

% A default variant value that is not used, makes sense only for multi valued variants
variant_default_not_used(node(ID, Package), Variant, Value)
  :- variant_default_value(node(ID, Package), Variant, Value),
     node_has_variant(node(ID, Package), Variant, VariantID),
     variant_type(VariantID, VariantType), VariantType == "multi",
     not attr("variant_value", node(ID, Package), Variant, Value),
     not propagated_variant_value(node(ID, Package), Variant, Value),
     % variant set explicitly don't count for this metric
     not attr("variant_set", node(ID, Package), Variant, Value),
     attr("node", node(ID, Package)).

% Treat 'none' in a special way - it cannot be combined with other
% values even if the variant is multi-valued
error(100, "{0} variant '{1}' cannot have values '{2}' and 'none'", Package, Variant, Value)
 :- attr("variant_value", node(X, Package), Variant, Value),
    attr("variant_value", node(X, Package), Variant, "none"),
    Value != "none",
    build(node(X, Package)).

% -- Auto variants
% These don't have to be declared in the package. We allow them to spring into
% existence when assigned a value.
variant_possible_value(PackageNode, Variant, Value)
  :- attr("variant_set", PackageNode, Variant, Value), auto_variant(Variant, _).

node_has_variant(PackageNode, Variant, VariantID)
  :- attr("variant_set", PackageNode, Variant, _), auto_variant(Variant, VariantID).

variant_single_value(PackageNode, Variant)
  :- node_has_variant(PackageNode, Variant, VariantID),
     auto_variant(Variant, VariantID),
     variant_type(VariantID, VariantType),
     VariantType != "multi".

% to respect requirements/preferences we need to define that an auto_variant is set
{ attr("variant_set", node(ID, Package), Variant, VariantValue)}
  :- auto_variant(Variant, _ ),
     condition_requirement(TriggerID, "variant_value", Package, Variant, VariantValue),
     pkg_fact(Package, condition_trigger(ConditionID, TriggerID)),
     requirement_group_member(ConditionID , Package, RequirementID),
     activate_requirement(node(ID, Package), RequirementID).

% suppress warnings about this atom being unset.  It's only set if some
% spec or some package sets it, and without this, clingo will give
% warnings like 'info: atom does not occur in any rule head'.
#defined variant_default_value_from_packages_yaml/3.
#defined variant_default_value_from_package_py/2.

%-----------------------------------------------------------------------------
% Propagation semantics
%-----------------------------------------------------------------------------

non_default_propagation(variant_value(Name, Value)) :- attr("propagate", RootNode, variant_value(Name, Value)).

% Propagation roots have a corresponding attr("propagate", ...)
propagate(RootNode, PropagatedAttribute) :- attr("propagate", RootNode, PropagatedAttribute), not non_default_propagation(PropagatedAttribute).
propagate(RootNode, PropagatedAttribute, EdgeTypes) :- attr("propagate", RootNode, PropagatedAttribute, EdgeTypes).

% Special case variants, to inject the source node in the propagated attribute
propagate(RootNode, variant_value(Name, Value, RootNode)) :- attr("propagate", RootNode, variant_value(Name, Value)).

% Propagate an attribute along edges to child nodes
propagate(ChildNode, PropagatedAttribute) :-
  propagate(ParentNode, PropagatedAttribute),
  depends_on(ParentNode, ChildNode).

% Project the source-tag (and value, respectively) out of propagate/2 explicitly.
% clingo v5 grounded `propagate(N, variant_value(V, Val, _))` via an internal
% #p_propagate projection auxiliary; clingo v6's --project-anonymous does the
% syntactic `_` -> `*` rewrite but skips the auxiliary, leaving `*` as a literal
% constant that never matches concrete sources derived through recursion.
propagated_variant_value(PackageNode, Variant, Value) :-
  propagate(PackageNode, variant_value(Variant, Value, Source)).

self_propagated_variant(PackageNode, Variant) :-
  propagate(PackageNode, variant_value(Variant, AnyValue, PackageNode)).

propagate(ChildNode, PropagatedAttribute, edge_types(DepType1, DepType2)) :-
  propagate(ParentNode, PropagatedAttribute, edge_types(DepType1, DepType2)),
  depends_on(ParentNode, ChildNode),
  1 { attr("depends_on", ParentNode, ChildNode, DepType1);  attr("depends_on", ParentNode, ChildNode, DepType2) }.

%-----------------------------------------------------------------------------
% Activation of propagated values
%-----------------------------------------------------------------------------

%----
% Variants
%----

% If a variant is propagated, and can be accepted, set its value
attr("variant_value", PackageNode, Variant, Value) :-
  propagated_variant_value(PackageNode, Variant, Value),
  node_has_variant(PackageNode, Variant, _),
  variant_possible_value(PackageNode, Variant, Value).

% If a variant is propagated, we cannot have extraneous values
variant_is_propagated(PackageNode, Variant) :-
  attr("variant_value", PackageNode, Variant, Value),
  propagated_variant_value(PackageNode, Variant, Value),
  not attr("variant_set", PackageNode, Variant).

:- variant_is_propagated(PackageNode, Variant),
   attr("variant_value", PackageNode, Variant, Value),
   not propagated_variant_value(PackageNode, Variant, Value).

error(100, "{0} and {1} cannot both propagate variant '{2}' to the shared dependency: {3}",
  Package1, Package2, Variant, Dependency) :-
  % The variant is a singlevalued variant
  variant_single_value(node(X, Package1), Variant),
  % Dependency is trying to propagate Variant with different values and is not the source package
  propagate(node(Z, Dependency), variant_value(Variant, Value1, node(X, Package1))),
  propagate(node(Z, Dependency), variant_value(Variant, Value2, node(Y, Package2))),
  % Package1 and Package2 and their values are different
  Package1 > Package2,  Value1 != Value2,
  not self_propagated_variant(node(Z, Dependency), Variant).

% Cannot propagate the same variant from two different packages if one is a dependency of the other
error(100, "{0} and {1} cannot both propagate variant '{2}'", Package1, Package2, Variant) :-
  % The variant is a single-valued variant
  variant_single_value(node(X, Package1), Variant),
  % Package1 and Package2 and their values are different
  Package1 != Package2,  Value1 != Value2,
  % Package2 is set to propagate the value from Package1
  propagate(node(Y, Package2), variant_value(Variant, Value2, node(X, Package2))),
  propagate(node(Y, Package2), variant_value(Variant, Value1, node(X, Package1))),
  variant_is_propagated(node(Y, Package2), Variant).

% Cannot propagate a variant if a different value was set for it in a dependency
error(100, "Cannot propagate the variant '{0}' from the package: {1} because package: {2} is set to exclude it", Variant, Source, Package) :-
  % Package has a Variant and Source is propagating Variant
  attr("variant_set", node(X, Package), Variant, Value1),
  % The packages and values are different
  Source != Package,  Value1 != Value2,
  % The variant is a single-valued variant
  variant_single_value(node(X, Package1), Variant),
  % A different value is being propagated from somewhere else
  propagate(node(X, Package), variant_value(Variant, Value2, node(Y, Source))).

%----
% Flags
%----

% A propagated flag implies:
% 1. The same flag type is not set on this node
% 2. This node has the same compilers as the propagation source

node_compiler(node(X, Package), node(Y, Compiler)) :- node_compiler(node(X, Package), node(Y, Compiler), Language).

node_compiler(node(X, Package), node(Y, Compiler), Language) :-
     attr("virtual_on_edge", node(X, Package), node(Y, Compiler), Language),
     compiler(Compiler), language(Language).

propagated_flag(node(PackageID, Package), node_flag(FlagType, Flag, FlagGroup, Source), SourceNode) :-
  propagate(node(PackageID, Package), node_flag(FlagType, Flag, FlagGroup, Source), _),
  not pkg_has_literal_flag_set(node(PackageID, Package), FlagType),
  % Same compilers as propagation source
  node_compiler(node(PackageID, Package), CompilerNode, Language) : node_compiler(SourceNode, CompilerNode, Language);
  attr("propagate", SourceNode, node_flag(FlagType, Flag, FlagGroup, Source), _),
  node(PackageID, Package) != SourceNode,
  not runtime(Package).

attr("node_flag", PackageNode, NodeFlag) :- propagated_flag(PackageNode, NodeFlag, _).

% Cannot propagate the same flag from two distinct sources
error(100, "{0} and {1} cannot both propagate compiler flags '{2}' to {3}", Source1, Source2, FlagType, Package) :-
  propagated_flag(node(ID, Package), node_flag(FlagType, _, _, _), node(_, Source1)),
  propagated_flag(node(ID, Package), node_flag(FlagType, _, _, _), node(_, Source2)),
  Source1 < Source2.

%----
% Compiler constraints
%----

% If a node is built, its compiler must satisfy the version bounds propagated by its dependents.
% The weight is lower than that of other version errors, so that the bound is reported as the
% cause when breaking it makes the problem satisfiable.
error(10, "a package that links or runs {0} requires it to be compiled with {1}@{2}", Package, Compiler, VersionRange) :-
   propagate(node(X, Package), node_version_satisfies(Compiler, VersionRange), _),
   attr("depends_on", node(X, Package), node(Y, Compiler), "build"),
   not version_constraint_satisfied(node(Y, Compiler), VersionRange),
   not runtime(Package).

% A concrete node constrains only the runtimes in its own unification set
runtime_bound_in_set(SetID, Runtime, VersionRange) :-
   attr("compatible_runtime", PackageNode, Runtime, VersionRange),
   concrete(PackageNode),
   unification_set(SetID, PackageNode).

attr("node_version_satisfies", node(X, Runtime), VersionRange) :-
   runtime_bound_in_set(SetID, Runtime, VersionRange),
   unification_set(SetID, node(X, Runtime)).

% If a compiler package is depended on with type link, it imposes its link dependencies
compiler_imposes_link_deps(Child, Hash) :-
  concrete(node(X, Child)),
  attr("hash", node(X, Child), Hash),
  compiler_package(Child), % Used to restrict grounding for this rule
  attr("depends_on", _, node(X, Child), "link").

% If a compiler package is a root, it imposes its link dependencies
compiler_imposes_link_deps(Child, Hash) :-
  attr("root", node(X, Child)),
  attr("hash", node(X, Child), Hash),
  compiler_package(Child).

% If a compiler is used for C on a package, it must provide C++ too, if need be, and vice-versa
:-  attr("virtual_on_edge", PackageNode, CompilerNode1, "c"),
    attr("virtual_on_edge", PackageNode, CompilerNode2, "cxx"),
    CompilerNode1 != CompilerNode2.

% Compiler-unmixing: 1st rule
unification_set_compiler("root", CompilerNode, Language) :-
    node_compiler(node(ID, Package), CompilerNode, Language),
    no_compiler_mixing(Language),
    not allow_mixing(Package),
    unification_set("root", node(ID, Package)).

% Compiler for a reused node
% This differs from compiler_from_reuse in that this is about x->y
% where y is a compiler and x is reused (compiler_from_reuse is
% is concerned with reuse of the compiler itself)
reused_node_compiler(PackageNode, node(CompilerHash, Compiler), Language) :-
    concrete(PackageNode),
    attr("concrete_build_dependency", PackageNode, Compiler, CompilerHash),
    attr("virtual_on_build_edge", PackageNode, Compiler, Language),
    language(Language).

% Compiler-unmixing: 2nd rule
% The compiler appears on a reused node as well as a built node. In
% that case there will be a generated node() with an ID.
% While easier to understand than rule 3, in fact this rule addresses
% a small set of use cases beyond rules 1 and 3: generally speaking
% rule 1 ensures that all non-reused nodes get a consistent compiler.
% Rule 3 generates compiler IDs that almost always fail the count
% rule, but does not "activate" when in combination with rule 1 when
% it is possible to propagate a compiler to another built node in the
% unification set. This in fact is only really used when the reused
% node compiler has a node(), but associated with a different
% unification set.
unification_set_compiler("root", CompilerNode, Language) :-
    reused_node_compiler(node(ID, Package), node(CompilerHash, Compiler), Language),
    attr("hash", CompilerNode, CompilerHash),
    no_compiler_mixing(Language),
    not allow_mixing(Package),
    unification_set("root", node(ID, Package)).

% Compiler-unmixing: 3rd rule
% If the compiler only appears in reused nodes, then there is no node()
% for it; this will always generate an error unless all nodes in the
% root unification set are reused.
unification_set_compiler("root", node(CompilerHash, Compiler), Language) :-
    reused_node_compiler(node(ID, Package), node(CompilerHash, Compiler), Language),
    not hash_is_assigned(CompilerHash),
    no_compiler_mixing(Language),
    not allow_mixing(Package),
    unification_set("root", node(ID, Package)).

#defined no_compiler_mixing/1.
#defined allow_mixing/1.

% You can't have >1 compiler for a given language if mixing is disabled
error(100, "Compiler mixing is disabled for the {0} language", Language) :-
    language(Language),
	  #count { CompilerNode : unification_set_compiler("root", CompilerNode, Language) } > 1.

%-----------------------------------------------------------------------------
% Runtimes
%-----------------------------------------------------------------------------

% Check whether the DAG has any built package
will_build_packages() :- build(X).

% "gcc-runtime" is always built
:- concrete(node(X, "gcc-runtime")), will_build_packages().

% The "gcc" linked to "gcc-runtime" must be used by at least another package
:- attr("depends_on", node(X, "gcc-runtime"), node(Y, "gcc"), "build"),
   node_compiler(_, node(_, "gcc")),
   not 2 { attr("depends_on", PackageNode, node(Y, "gcc"), "build") : attr("node", PackageNode) }.


%-----------------------------------------------------------------------------
% Platform semantics
%-----------------------------------------------------------------------------

% NOTE: Currently we have a single allowed platform per DAG, therefore there is no
% need to have additional optimization criteria. If we ever add cross-platform dags,
% this needs to be changed.
:- 2 { allowed_platform(Platform) }.

1 { attr("node_platform", PackageNode, Platform) : allowed_platform(Platform) } 1
  :- attr("node", PackageNode).

error(100, "'{0} platform={1}' is not compatible with this machine (platform={2})", Package, Platform, Allowed)
  :- attr("node_platform", node(X, Package), Platform),
     not allowed_platform(Platform),
     allowed_platform(Allowed).

% The error above explains the situation; the generic multiple-values error would only add noise.
multiple_values_explained(node(X, Package), "node_platform")
  :- attr("node_platform", node(X, Package), Platform), not allowed_platform(Platform).

% setting platform on a node is a hard constraint
attr("node_platform", PackageNode, Platform)
 :- attr("node", PackageNode), attr("node_platform_set", PackageNode, Platform).

% platform is set if set to anything
attr("node_platform_set", PackageNode) :- attr("node_platform_set", PackageNode, _).

%-----------------------------------------------------------------------------
% OS semantics
%-----------------------------------------------------------------------------
% convert weighted OS declarations to simple one
os(OS) :- os(OS, _).

% one os per node
{ attr("node_os", PackageNode, OS) : os(OS) } :- attr("node", PackageNode).

% can't have a non-buildable OS on a node we need to build
error(100, "Cannot select '{0} os={1}' (operating system '{1}' is not buildable)", Package, OS)
 :- build(node(X, Package)),
    attr("node_os", node(X, Package), OS),
    not buildable_os(OS).

% give OS choice weights according to os declarations
node_os_weight(PackageNode, Weight)
 :- attr("node", PackageNode),
    attr("node_os", PackageNode, OS),
    os(OS, Weight).

% If an OS is set explicitly respect the value
attr("node_os", PackageNode, OS) :- attr("node_os_set", PackageNode, OS), attr("node", PackageNode).

#defined os_compatible/2.

%-----------------------------------------------------------------------------
% Target semantics
%-----------------------------------------------------------------------------

% Each node has only one target chosen among the known targets
1 { attr("node_target", PackageNode, Target) : target(Target) } 1 :- attr("node", PackageNode).

% If a node must satisfy a target constraint, enforce it. A target unknown to this machine is
% reported by a dedicated error below, so don't repeat the mismatch for it here.
error(10, "'{0} target={1}' cannot satisfy constraint 'target={2}'", Package, Target, Constraint)
  :- attr("node_target", node(X, Package), Target),
     attr("node_target_satisfies", node(X, Package), Constraint),
     not target_satisfies(Constraint, Target),
     not multiple_values_explained(node(X, Package), "node_target").

% If a node has a target and the target satisfies a constraint, then the target
% associated with the node satisfies the same constraint
attr("node_target_satisfies", PackageNode, Constraint)
  :- attr("node_target", PackageNode, Target), target_satisfies(Constraint, Target).

% If a node has a target, all of its dependencies must be compatible with that target
error(100, "Cannot find compatible targets for {0} and {1}", Package, Dependency)
  :- attr("depends_on", node(X, Package), node(Y, Dependency), Type), Type != "build",
     attr("node_target", node(X, Package), Target),
     not node_target_compatible(node(Y, Dependency), Target).

% Intermediate step for performance reasons
% When the integrity constraint above was formulated including this logic
% we suffered a substantial performance penalty
node_target_compatible(ChildNode, ParentTarget)
 :- attr("node_target", ChildNode, ChildTarget),
    target_compatible(ParentTarget, ChildTarget).

#defined target_satisfies/2.
compiler(Compiler) :- target_supported(Compiler, _, _).

% Can't use targets on node if the compiler for the node doesn't support them
language("c").
language("cuda-lang").
language("cxx").
language("fortran").
language("hip-lang").
language_runtime("fortran-rt").

error(10, "Only external, or concrete, compilers are allowed for the {0} language", Language)
  :- provider(ProviderNode, node(_, Language)),
     language(Language),
     build(ProviderNode).

error(10, "{0} compiler '{2}@{3}' incompatible with 'target={1}'", Package, Target, Compiler, Version)
  :- attr("node_target", node(X, Package), Target),
     node_compiler(node(X, Package), node(Y, Compiler)),
     attr("version", node(Y, Compiler), Version),
     target_not_supported(Compiler, Version, Target),
     build(node(X, Package)).

#defined target_supported/3.
#defined target_not_supported/3.

% if a target is set explicitly, respect it
attr("node_target", PackageNode, Target)
 :- attr("node", PackageNode), attr("node_target_set", PackageNode, Target).

node_target_weight(PackageNode, MinWeight)
 :- attr("node", PackageNode),
    attr("node_target", PackageNode, Target),
    target(Target),
    MinWeight = #min { Weight : target_weight(Target, Weight) }.

:- attr("node_target", PackageNode, Target), not has_target_weight(PackageNode).

% compatibility rules for targets among nodes
node_target_match(ParentNode, DependencyNode)
  :- attr("depends_on", ParentNode, DependencyNode, Type), Type != "build",
     attr("node_target", ParentNode, Target),
     attr("node_target", DependencyNode, Target).

node_target_mismatch(ParentNode, DependencyNode)
  :- attr("depends_on", ParentNode, DependencyNode, Type), Type != "build",
     not node_target_match(ParentNode, DependencyNode).

% disallow reusing concrete specs that don't have a compatible target
error(100, "'{0} target={1}' is not compatible with this machine", Package, Target)
  :- attr("node", node(X, Package)),
     attr("node_target", node(X, Package), Target),
     not target(Target).

% The error above explains the situation; the generic multiple-values error would only add noise.
multiple_values_explained(node(X, Package), "node_target")
  :- attr("node_target", node(X, Package), Target), not target(Target).

%-----------------------------------------------------------------------------
% Compiler flags
%-----------------------------------------------------------------------------

attr("node_flag", PackageNode, NodeFlag) :- attr("node_flag_set", PackageNode, NodeFlag).

% If we set "foo %bar cflags=A ^fee %bar cflags=B" we want two nodes for "bar"
error(100, "Cannot set multiple {0} values for {1} from cli", FlagType, Package)
:- attr("node_flag_set", node(X, Package), node_flag(FlagType, _, FlagGroup1, "literal")),
   attr("node_flag_set", node(X, Package), node_flag(FlagType, _, FlagGroup2, "literal")),
   FlagGroup1 < FlagGroup2.

%-----------------------------------------------------------------------------
% Installed Packages
%-----------------------------------------------------------------------------

#defined installed_hash/2.
#defined abi_splice_conditions_hold/4.

% These are the previously concretized attributes of the installed package as
% a hash. It has the general form:
% hash_attr(Hash, Attribute, PackageName, Args*)
#defined hash_attr/3.
#defined hash_attr/4.
#defined hash_attr/5.
#defined hash_attr/6.
#defined hash_attr/7.

{ attr("hash", node(ID, PackageName), Hash): installed_hash(PackageName, Hash) } 1 :-
  attr("node", node(ID, PackageName)).
% you can't choose an installed hash for a dev spec
:- attr("hash", PackageNode, Hash), attr("variant_value", PackageNode, "dev_path", _).
% You can't install a hash, if it is not installed, or imposable by a spec being reused
:- attr("hash", node(ID, Package), Hash),
   not installed_hash(Package, Hash),
   not imposable_hash(Package, Hash).

% Hashes the solver knows about only because they belong to the DAG of a spec that can be
% reused. Since they are not in the choice rule above, they cannot be selected by an arbitrary
% node, but the spec owning them can still impose them. This is what keeps the dependencies of
% a compiler available when "concretizer:reuse" excludes them: compilers installed by Spack are
% always reusable, their dependencies are not reusable on their own.
#defined imposable_hash/2.

% hash_attrs are versions, but can_splice_attr are usually node_version_satisfies
hash_attr(Hash, "node_version_satisfies", PackageName, Constraint) :-
  hash_attr(Hash, "version", PackageName, Version),
  pkg_fact(PackageName, version_order(Version, VersionIdx)),
  pkg_fact(PackageName, version_range(Constraint, MinIdx, MaxIdx)),
  VersionIdx >= MinIdx, VersionIdx <= MaxIdx.

% This recovers the exact semantics for hash reuse hash and depends_on are where
% splices are decided, and virtual_on_edge can result in name-changes, which is
% why they are all treated separately.

imposed_constraint(Hash, Attr, PackageName) :- hash_attr(Hash, Attr, PackageName), Attr != "virtual_node".

imposed_constraint(Hash, Attr, PackageName, A1) :- hash_attr(Hash, Attr, PackageName, A1), Attr != "hash".

imposed_constraint(Hash, Attr, PackageName, A1, A2) :-
  hash_attr(Hash, Attr, PackageName, A1, A2),
  Attr != "depends_on",
  Attr != "virtual_on_edge".

imposed_constraint(Hash, Attr, PackageName, A1, A2, A3) :- hash_attr(Hash, Attr, PackageName, A1, A2, A3).
imposed_constraint(Hash, "hash", PackageName, Hash) :- installed_hash(PackageName, Hash).

% If a compiler does not need to impose its link dependencies, we just enforce "run"
% dependency, so we can get by with a much smaller search space.
avoid_link_dependency(Hash, DepName) :-
  hash_attr(Hash, "depends_on", PackageName, DepName, "link"),
  not hash_attr(Hash, "depends_on", PackageName, DepName, "run"),
  hash_attr(Hash, "hash", DepName, DepHash),
  compiler_package(PackageName),
  not compiler_imposes_link_deps(PackageName, Hash).

% When a compiler is not used as a library, its transitive run-type dependencies are unified in the
% build environment (they appear in PATH etc.), but their pure link-type dependencies are NOT. This
% is different from unification sets that include all link/run deps: the goal is to avoid imposing
% transitive link constraints from the toolchain, which would add to max_dupes and require us to
% increase the max_dupes threshold for many packages.

% Base case: direct run dep of a non-library compiler
compiler_non_lib_run_dep(DepHash, DepName) :-
  compiler_package(CompilerName),
  not compiler_imposes_link_deps(CompilerName, CompilerHash),
  hash_attr(CompilerHash, "depends_on", CompilerName, DepName, "run"),
  hash_attr(CompilerHash, "hash", DepName, DepHash).

% Recursive case: run deps of run deps (full transitive closure)
compiler_non_lib_run_dep(TransDepHash, TransDepName) :-
  compiler_non_lib_run_dep(DepHash, DepName),
  hash_attr(DepHash, "depends_on", DepName, TransDepName, "run"),
  hash_attr(DepHash, "hash", TransDepName, TransDepHash).

% Pure link deps (link but not run) of any node in that closure are avoided
avoid_link_dependency(DepHash, LinkDepName) :-
  compiler_non_lib_run_dep(DepHash, DepName),
  hash_attr(DepHash, "depends_on", DepName, LinkDepName, "link"),
  not hash_attr(DepHash, "depends_on", DepName, LinkDepName, "run").

% Auxiliary splice predicates (project away unused arguments).
any_splice_holds_for(DepNode) :- abi_splice_conditions_hold(_, DepNode, _, _).
any_splice_holds_for_hash(ChildName, ChildHash) :- abi_splice_conditions_hold(_, _, ChildName, ChildHash).
splice_at_hash_exists(DepName, DepHash) :- attr("splice_at_hash", _, _, DepName, DepHash).
any_splice_at_hash_for_dep(DepName) :- attr("splice_at_hash", _, _, DepName, _).

% Without splicing, we simply recover the exact semantics
imposed_constraint(ParentHash, "hash", ChildName, ChildHash) :-
  hash_attr(ParentHash, "hash", ChildName, ChildHash),
  ChildHash != ParentHash,
  not avoid_link_dependency(ParentHash, ChildName),
  not any_splice_holds_for_hash(ChildName, ChildHash).

imposed_constraint(Hash, "depends_on", PackageName, DepName, Type) :-
  hash_attr(Hash, "depends_on", PackageName, DepName, Type),
  hash_attr(Hash, "hash", DepName, DepHash),
  not avoid_link_dependency(Hash, DepName),
  not splice_at_hash_exists(DepName, DepHash).

imposed_constraint(Hash, "virtual_on_edge", PackageName, DepName, VirtName) :-
  hash_attr(Hash, "virtual_on_edge", PackageName, DepName, VirtName),
  not avoid_link_dependency(Hash, DepName),
  not any_splice_at_hash_for_dep(DepName).

imposed_constraint(Hash, "virtual_node", VirtName) :-
  hash_attr(Hash, "virtual_on_edge", PackageName, DepName, VirtName),
  hash_attr(Hash, "virtual_node", VirtName),
  not avoid_link_dependency(Hash, DepName),
  not any_splice_at_hash_for_dep(DepName).


% Rules pertaining to attr("splice_at_hash") and abi_splice_conditions_hold will
% be conditionally loaded from splices.lp

impose(Hash, PackageNode) :- attr("hash", PackageNode, Hash), attr("node", PackageNode).

% If there is not a hash for a package, we build it.
build(PackageNode) :- attr("node", PackageNode), not concrete(PackageNode).

% This statement, which is a hidden feature of clingo, let us avoid cycles in the DAG
#edge (A, B) : depends_on(A, B).

%-----------------------------------------------------------------------------------------
% Optimization
%-----------------------------------------------------------------------------------------
%
% Minimizing builds is tricky. We want a minimizing criterion
% because we want to reuse what is available, but
% we also want things that are built to stick to *default preferences* from
% the package and from the user. We therefore treat built specs differently and apply
% a different set of optimization criteria to them. Spack's *first* priority is to
% reuse what it *can*, but if it builds something, the built specs will respect
% defaults and preferences.  This is implemented by bumping the priority of optimization
% criteria for built specs -- so that they take precedence over the otherwise
% topmost-priority criterion to reuse what is installed.
%
%-----------------------------------------------------------------------------
% How to optimize the spec (high to low priority)
%-----------------------------------------------------------------------------
%
% +-----+-----------------------------------------------------------------+
% |prio |     high <---                                    ---> low       |
% |-----|-------+------+-----------------+-------+-----------------+------|
% |loc  | error | high |      built      | hinge |    concrete     | low  |
% |-----|-------|------|-----------------|-------|-----------------|------|
% |type | n/a   | n/a  |  fixed & level  | n/a   |  fixed & level  | n/a  |
% |-----|-------|------|------+------+---|-------|------+------+---|------|
% |level| n/a   | n/a  |  L0  |  L1  |...| n/a   |  L0  |  L1  |...| n/a  |
% |-----|-------|------|------|------|---|-------|------|------|---|------|
% |index| 1000  |0|1|..|0|1|..|0|1|..|...|0|1|...|0|1|..|0|1|..|...|0|1|..|
% +-----+-------+------+------+------+---+-------+------+------+---+------+
%
% Locations:
%   "error"     Highest priority (used for errors)
%   "high"      Higher priority than built and concrete criteria
%   "built"     Priority for built specs
%   "hinge"     Priority between built and concrete specs
%   "concrete"  Priority for concrete specs
%   "low"       Priority below concrete specs
%
% Types:
%   "fixed"     Criteria dependent on built/concrete. Independent of level
%   "level"     Criteria dependent on built/concrete and level
%
%   Types are relevant only for built and concrete locations. "fixed" and
%   "level" share the same index "namespace" per level. "fixed" criteria are
%   only active level specified by `opt_criterion`.
%
% Note that level(PackageNode, Level)  is a computed value from the DAG and
% is only used for "level" criteria.
%
% !! LEVEL IS NOT IMPLEMENTED AT THE MOMENT BUT KEPT HERE AS PLACEHOLDER !!

% Constants for calculating optimization criterion priority
%   level_opt is level & fixed per level
%   indep_opt is per high/hinge/low
#const max_depth = 1.
#const level_opt = 32.
#const indep_opt = 16.
%   location
#const low_offset   = 0.
#const concr_offset = low_offset + indep_opt.
#const hinge_offset = concr_offset + max_depth * level_opt.
#const built_offset = hinge_offset + indep_opt.
#const high_offset  = built_offset + max_depth * level_opt.
#const error_offset = high_offset + indep_opt.
%   type
#const fixed_offset = (max_depth - 1) * level_opt.

% Build priority

treat_node_as_concrete(node(X, Package)) :- attr("node", node(X, Package)), runtime(Package).

build_priority(PackageNode, built_offset) :- build(PackageNode), attr("node", PackageNode), not treat_node_as_concrete(PackageNode).
build_priority(PackageNode, concr_offset) :- build(PackageNode), attr("node", PackageNode), treat_node_as_concrete(PackageNode).
build_priority(PackageNode, concr_offset) :- concrete(PackageNode), attr("node", PackageNode).

%----------------------------------------------------------------------
% Errors
%----------------------------------------------------------------------
% Some errors are handled as rules instead of constraints because
% it allows us to explain why something failed.
#minimize{ 0@error_offset: #true}.

#minimize{ Weight@error_offset,Msg: error(Weight, Msg) }.
#minimize{ Weight@error_offset,Msg,Arg1: error(Weight, Msg, Arg1) }.
#minimize{ Weight@error_offset,Msg,Arg1,Arg2: error(Weight, Msg, Arg1, Arg2) }.
#minimize{ Weight@error_offset,Msg,Arg1,Arg2,Arg3: error(Weight, Msg, Arg1, Arg2, Arg3) }.
#minimize{ Weight@error_offset,Msg,Arg1,Arg2,Arg3,Arg4: error(Weight, Msg, Arg1, Arg2, Arg3, Arg4) }.

%-----------------------------------------------------------------------------
% Optimization Criteria
%-----------------------------------------------------------------------------
% opt_criterion(Priority, Location, Type, Level (for fixed only), Description)

opt_criterion(0, "high", "", 0, "requirement weight").

opt_criterion(11, "built", "fixed", 0, "version badness (roots)").
opt_criterion(10, "built", "fixed", 0, "variant penalty (roots)").
opt_criterion(9, "built", "fixed", 0, "default values of variants not being used (roots)").
opt_criterion(8, "built", "fixed", 0, "preferred compilers").
opt_criterion(7, "built", "fixed", 0, "compiler penalty from reuse").
opt_criterion(6, "built", "fixed", 0, "variant penalty (non-roots)").
opt_criterion(5, "built", "fixed", 0, "preferred providers (excluded compilers and language runtimes)").
opt_criterion(4, "built", "fixed", 0, "number of compilers used on the same node").
opt_criterion(3, "built", "fixed", 0, "non-preferred OS's").
opt_criterion(2, "built", "fixed", 0, "version badness (non roots)").
opt_criterion(1, "built", "fixed", 0, "default values of variants not being used (non-roots)").
opt_criterion(0, "built", "fixed", 0, "preferred providers (language runtimes)").

opt_criterion(2, "hinge", "", 0, "number of packages to build (vs. reuse)").
opt_criterion(1, "hinge", "", 0, "number of nodes from the same package").
opt_criterion(0, "hinge", "", 0, "build unification sets").

opt_criterion(11, "concr", "fixed", 0, "version badness (roots)").
opt_criterion(10, "concr", "fixed", 0, "variant penalty (roots)").
opt_criterion(9, "concr", "fixed", 0, "default values of variants not being used (roots)").
opt_criterion(8, "concr", "fixed", 0, "preferred compilers").
opt_criterion(7, "concr", "fixed", 0, "compiler penalty from reuse").
opt_criterion(6, "concr", "fixed", 0, "variant penalty (non-roots)").
opt_criterion(5, "concr", "fixed", 0, "preferred providers (excluded compilers and language runtimes)").
opt_criterion(4, "concr", "fixed", 0, "number of compilers used on the same node").
opt_criterion(3, "concr", "fixed", 0, "non-preferred OS's").
opt_criterion(2, "concr", "fixed", 0, "version badness (non roots)").
opt_criterion(1, "concr", "fixed", 0, "default values of variants not being used (non-roots)").
opt_criterion(0, "concr", "fixed", 0, "preferred providers (language runtimes)").

opt_criterion(7, "low", "", 0, "target mismatches (built nodes)").
opt_criterion(6, "low", "", 0, "non-preferred targets").
opt_criterion(5, "low", "", 0, "target mismatches (reused nodes)").
opt_criterion(4, "low", "", 0, "version badness (runtimes)").
opt_criterion(3, "low", "", 0, "non-preferred targets (runtimes)").
opt_criterion(2, "low", "", 0, "providers on edges").
% Before "version badness on edges", whose cost does not depend on how duplicates are numbered
opt_criterion(1, "low", "", 0, "penalty on symmetric duplicates").
opt_criterion(0, "low", "", 0, "version badness on edges").

%----------------------------------------------------------------------------
% Show optimization criteria
%----------------------------------------------------------------------------
% These statements ensure that the optimization criteria are displayed
% they also serve as examples of correct priority calculation - this should
% be used when writing the actual minimization criteria

% compute criteria priority
opt_priority(Priority, high_offset, "high", "", Description) :-
    opt_criterion(N, "high", _, _, Description),
    Priority = N + high_offset.

opt_priority(Priority, built_offset, "built", "fixed", Description) :-
    opt_criterion(N, "built", "fixed", Level, Description),
    Priority = N + built_offset + fixed_offset - (Level*level_opt).

opt_priority(Priority, hinge_offset, "hinge", "", Description) :-
    opt_criterion(N, "hinge", _, _, Description),
    Priority = N + hinge_offset.

opt_priority(Priority, concr_offset, "concr", "fixed", Description) :-
    opt_criterion(N, "concr", "fixed", Level, Description),
    Priority = N + concr_offset + fixed_offset - (Level*level_opt).

opt_priority(Priority, low_offset, "low", "", Description) :-
    opt_criterion(N, "low", _, _, Description),
    Priority = N + low_offset.

% show criteria
#minimize { 0@Priority: opt_priority(Priority, _, _, _, _) }.

%-----------------------------------------------------------------------------
% Optimization minimize blocks
%-----------------------------------------------------------------------------
% The actual minimize statements for the optimization criteria. Note that in
% order to use `opt_priority` to bind Priority for the minimize statement, the
% last field has to match `opt_criterion` exactly,

% A condition group specifies one or more specs that must be satisfied.
% Specs declared first are preferred, so we assign increasing weights and
% minimize the weights.
#minimize {
    Weight@Priority, PackageNode,Group
    : requirement_penalty(PackageNode, Group, Weight),
      opt_priority(Priority, _, _, _, "requirement weight");

    Weight@Priority, PackageNode,Language,Group
    : requirement_penalty(PackageNode, Language, Group, Weight),
      opt_priority(Priority, _, _, _, "requirement weight")
}.

% Try hard to reuse installed packages (i.e., minimize the number built)
#minimize {
    1@Priority, PackageNode
    : build(PackageNode), not treat_node_as_concrete(PackageNode),
      opt_priority(Priority, _, _, _, "number of packages to build (vs. reuse)")
}.

% Minimize number of nodes from the same package
#minimize {
    ID@Priority, Package
    : attr("node", node(ID, Package)), not is_self_build_req(node(ID, Package)),
      opt_priority(Priority, _, _, _, "number of nodes from the same package");
    ID@Priority, Package
    : attr("virtual_node", node(ID, Package)),
      opt_priority(Priority, _, _, _, "number of nodes from the same package")
}.
#defined optimize_for_reuse/0.

% Minimize the unification set ID used for build dependencies. This reduces the number of optimal
% solutions that differ only by which node belongs to which unification set.
#minimize{
    ID@Priority, ParentNode
    : build_set_id(ParentNode, ID),
      opt_priority(Priority, _, _, _, "build unification sets")
}.

% Minimize the:
% 1. Version weight
% 2. Number of variants with a non default value, if not set
% for the root package.
#minimize {
    Weight@Priority, PackageNode
    : attr("root", PackageNode),
      version_weight(PackageNode, Weight),
      build_priority(PackageNode, BuildPriority),
      opt_priority(Priority, BuildPriority, _, _, "version badness (roots)")
}.

#minimize {
    Penalty@Priority, PackageNode,Variant,Value
    : variant_penalty(PackageNode, Variant, Value, Penalty),
      attr("root", PackageNode),
      build_priority(PackageNode, BuildPriority),
      opt_priority(Priority, BuildPriority, _, _, "variant penalty (roots)")
}.

#minimize{
    1@Priority, PackageNode,Variant,Value
    : variant_default_not_used(PackageNode, Variant, Value),
      attr("root", PackageNode),
      build_priority(PackageNode, BuildPriority),
      opt_priority(Priority, BuildPriority, _, _, "default values of variants not being used (roots)")
}.

% Choose the preferred compiler before penalizing variants, to avoid that a variant penalty
% on e.g. gcc causes clingo to pick another compiler e.g. llvm
#minimize{ 
    Weight@Priority, ProviderNode,X,Virtual
    : provider_weight(ProviderNode, node(X, Virtual), Weight),
      language(Virtual),
      build_priority(ProviderNode, BuildPriority),
      opt_priority(Priority, BuildPriority, _, _, "preferred compilers")
}.

#minimize{
    1@Priority, Hash
    : compiler_penalty_from_reuse(Hash),
      opt_priority(Priority, concr_offset, _, _, "compiler penalty from reuse")
}.

% Try to use default variants or variants that have been set
#minimize { 
    Penalty@Priority, PackageNode,Variant,Value
    : variant_penalty(PackageNode, Variant, Value, Penalty),
      not attr("root", PackageNode),
      build_priority(PackageNode, BuildPriority),
      opt_priority(Priority, BuildPriority, _, _, "variant penalty (non-roots)")
}.

% Minimize the weights of all the other providers (mpi, lapack, etc.).
% The penalty for a provider that is not a root, when a root could provide the virtual,
% must be larger than any provider weight.
#minimize{
    Weight@Priority, ProviderNode,X,Virtual
    : provider_weight(ProviderNode, node(X, Virtual), Weight),
      not language(Virtual), not language_runtime(Virtual),
      build_priority(ProviderNode, BuildPriority),
      opt_priority(Priority, BuildPriority, _, _, "preferred providers (excluded compilers and language runtimes)");
    1000@Priority, ProviderNode,Virtual,"not a root"
    : provider_not_among_roots(ProviderNode, Virtual),
      build_priority(ProviderNode, BuildPriority),
      opt_priority(Priority, BuildPriority, _, _, "preferred providers (excluded compilers and language runtimes)")
}.

% Minimize the number of compilers used on nodes
compiler_penalty(PackageNode, C-1) :-
   C = #count { CompilerNode : node_compiler(PackageNode, CompilerNode) },
   node_compiler(PackageNode, _), C > 0.

#minimize{
    Penalty@Priority, PackageNode
    : compiler_penalty(PackageNode, Penalty),
      build_priority(PackageNode, BuildPriority),
      opt_priority(Priority, BuildPriority, _, _, "number of compilers used on the same node")
}.

% Minimize non-preferred OS's
#minimize{
    Weight@Priority, PackageNode
    : node_os_weight(PackageNode, Weight),
      build_priority(PackageNode, BuildPriority),
      opt_priority(Priority, BuildPriority, _, _, "non-preferred OS's")
}.

% Choose more recent versions for nodes
#minimize{
    Weight@Priority, node(X, Package)
    : version_weight(node(X, Package), Weight),
      not attr("root", node(X, Package)),
      not runtime(Package),
      build_priority(node(X, Package), BuildPriority),
      opt_priority(Priority, BuildPriority, _, _, "version badness (non roots)")
}.

% Try to use all the default values of variants
#minimize{
    1@Priority, PackageNode,Variant,Value
    : variant_default_not_used(PackageNode, Variant, Value),
      not attr("root", PackageNode),
      build_priority(PackageNode, BuildPriority),
      opt_priority(Priority, BuildPriority, _, _, "default values of variants not being used (non-roots)")
}.

% Prefer more optimal providers for language runtimes.
#minimize{
    Weight@Priority, ProviderNode,X,Virtual
    : provider_weight(ProviderNode, node(X, Virtual), Weight),
      language_runtime(Virtual),
      build_priority(ProviderNode, BuildPriority),
      opt_priority(Priority, BuildPriority, _, _, "preferred providers (language runtimes)")
}.

% Build and concrete mismatches are sandwiched between node target penalty so that
% we can still reuse an old, available target and build a more specific software on
% top of it by default
#minimize{
    1@Priority, PackageNode,node(ID, Dependency)
    : node_target_mismatch(PackageNode, node(ID, Dependency)),
      not runtime(Dependency),
      build_priority(node(ID, Dependency), built_offset),
      opt_priority(Priority, _, _, _, "target mismatches (built nodes)")
}.

#minimize{
    Weight@Priority, node(X, Package)
    : node_target_weight(node(X, Package), Weight),
      not runtime(Package),
      opt_priority(Priority, _, _, _, "non-preferred targets")
}.

#minimize{
    1@Priority, PackageNode,node(ID, Dependency)
    : node_target_mismatch(PackageNode, node(ID, Dependency)),
      not runtime(Dependency),
      build_priority(node(ID, Dependency), concr_offset),
      opt_priority(Priority, _, _, _, "target mismatches (reused nodes)")
}.

% Choose more recent versions for runtimes
#minimize{
    Weight@Priority, node(X, Package)
    : version_weight(node(X, Package), Weight),
      runtime(Package),
      opt_priority(Priority, _, _, _, "version badness (runtimes)")
}.

% Choose best target for runtimes
#minimize{
    Weight@Priority, node(X, Package)
    : node_target_weight(node(X, Package), Weight),
      runtime(Package),
      opt_priority(Priority, _, _, _, "non-preferred targets (runtimes)")
}.

% Try to use the most optimal providers as much as possible
#minimize{
    Weight@Priority, ParentNode,ProviderNode,node(X, Virtual)
    : provider_weight(ProviderNode, node(X, Virtual), Weight),
      max_dupes(Virtual, MaxDupes), MaxDupes > 1,
      not attr("root", ProviderNode),
      language(Virtual),
      depends_on(ParentNode, ProviderNode),
      opt_priority(Priority, _, _, _, "providers on edges")
}.

% weight_shifted(Weight, Shifted, I) holds for Shifted = Weight / 2**I, with integer division
weight_shifted(Weight, Weight, 0) :- pkg_fact(_, version_declared(_, Weight)).
weight_shifted(Weight, Shifted / 2, I + 1) :- weight_shifted(Weight, Shifted, I), Shifted > 1.

% weight_bit(Weight, I) holds if bit I of Weight is set
weight_bit(Weight, I) :- weight_shifted(Weight, Shifted, I), Shifted \ 2 = 1.

version_weight_bit(node(X, Package), I)
  :- version_weight(node(X, Package), Weight),
     multiple_unification_sets(Package),
     weight_bit(Weight, I).

% Try to use latest versions of nodes as much as possible.
%
% A node has a single version weight, so summing 2**I over its bits gives
% the same cost as summing the weight. The weights are encoded as bits to
% reduce the size of the grounded program.
%
% For a node with V possible versions and P possible parents:
% - Minimizing the weight grounds V * P elements.
% - Minimizing the bits grounds about log2(V) * P elements
% because all the versions with bit I set map to the same version_weight_bit/2 atom.
#minimize{
    2 ** I@Priority, ParentNode,node(X, Package),I
    : version_weight_bit(node(X, Package), I),
      not attr("root", node(X, Package)),
      depends_on(ParentNode, node(X, Package)),
      opt_priority(Priority, _, _, _, "version badness on edges")
}.

% Reduce symmetry on duplicates
#minimize{
    Weight@Priority, PackageNode,Reason
    : duplicate_penalty(PackageNode, Weight, Reason),
      opt_priority(Priority, _, _, _, "penalty on symmetric duplicates")
}.


%-----------
% Notes
%-----------

% [1] Clingo ensures a total ordering among all atoms. We rely on that total ordering
%     to reduce symmetry in the solution by checking `<` instead of `!=` in symmetric
%     cases. These choices are made without loss of generality.
