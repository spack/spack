% Copyright Spack Project Developers. See COPYRIGHT file for details.
%
% SPDX-License-Identifier: (Apache-2.0 OR MIT)

% A direct dependency is either a runtime requirement, or a build requirement
1 {
  build_requirement(PackageNode, node(0..X-1, DirectDependency)) : max_dupes(DirectDependency, X);
  runtime_requirement(PackageNode, node(0..X-1, DirectDependency)) : max_dupes(DirectDependency, X)
} 1 :- attr("direct_dependency", PackageNode, node_requirement("node", DirectDependency)),
       build(PackageNode).

1 {
  concrete_build_requirement(PackageNode, DirectDependency);
  runtime_requirement(PackageNode, node(0..X-1, DirectDependency)) : max_dupes(DirectDependency, X)
} 1 :- attr("direct_dependency", PackageNode, node_requirement("node", DirectDependency)),
       concrete(PackageNode).

direct_dependency(ParentNode, ChildNode) :- build_requirement(ParentNode, ChildNode).
direct_dependency(ParentNode, ChildNode) :- runtime_requirement(ParentNode, ChildNode).

%%%%
% Build requirement
%%%%

% A build requirement that is not concrete has a "build" only dependency
attr("depends_on", node(X, Parent), node(Y, BuildDependency), "build") :-
 build_requirement(node(X, Parent), node(Y, BuildDependency)),
 build(node(X, Parent)).

% Any other dependency type is forbidden
:- build_requirement(ParentNode, ChildNode),
   build(ParentNode),
   attr("depends_on", ParentNode, ChildNode, Type), Type != "build".

:- concrete_build_requirement(ParentNode, ChildPackage),
   concrete(ParentNode),
   attr("depends_on", ParentNode, node(_, ChildPackage), _).

%%%%
% Runtime requirement
%%%%

:- runtime_requirement(ParentNode, ChildNode),
   not 1 { attr("depends_on", ParentNode, ChildNode, "link"); attr("depends_on", ParentNode, ChildNode, "run") }.

%%%%
% Attributes requested on a direct dependency, e.g. %gcc@14 or %c=gcc languages:=c
%%%%

attr(AttributeName, node(X, ChildPackage), A1)
  :- direct_dependency(ParentNode, node(X, ChildPackage)),
     attr("direct_dependency", ParentNode, node_requirement(AttributeName, ChildPackage, A1)),
     AttributeName != "provider_set",
     AttributeName != "edge_type".

attr(AttributeName, node(X, ChildPackage), A1, A2)
  :- direct_dependency(ParentNode, node(X, ChildPackage)),
     attr("direct_dependency", ParentNode, node_requirement(AttributeName, ChildPackage, A1, A2)),
     AttributeName != "concrete_variant_set",
     AttributeName != "virtual_on_edge".

% := on a direct dependency, with the ID of the condition that imposes it
concrete_variant_on_direct_dependency(node(X, Parent), ChildPackage, Variant, Value, ID)
  :- imposed_constraint(ID, "direct_dependency", Parent, node_requirement("concrete_variant_set", ChildPackage, Variant, Value)),
     impose(ID, PackageNode),
     imposed_nodes(PackageNode, node(X, Parent)).

% The origin of := is the condition and the parent, so that requests from different sources,
% or on different parents, are checked separately
attr("concrete_variant_set", node(X, ChildPackage), Variant, Value, direct_dependency(ID, ParentNode))
  :- direct_dependency(ParentNode, node(X, ChildPackage)),
     concrete_variant_on_direct_dependency(ParentNode, ChildPackage, Variant, Value, ID).

attr(AttributeName, node(X, ChildPackage), A1, A2, A3)
  :- direct_dependency(ParentNode, node(X, ChildPackage)),
     attr("direct_dependency", ParentNode, node_requirement(AttributeName, ChildPackage, A1, A2, A3)).

attr(AttributeName, node(X, ChildPackage), A1, A2, A3, A4)
  :- direct_dependency(ParentNode, node(X, ChildPackage)),
     attr("direct_dependency", ParentNode, node_requirement(AttributeName, ChildPackage, A1, A2, A3, A4)).

%%%%
% Dependency types requested on a direct dependency, e.g. %[deptypes=link] foo
%%%%

requested_edge_type(ParentNode, Child, Type)
  :- attr("direct_dependency", ParentNode, node_requirement("edge_type", Child, Type)).

% For grounding performance, the 4th argument keeps the matched node in the head, so that gringo
% does not project it into an auxiliary rule without the requested_edge_type guard, grounded for
% every possible dependency.
% Child is a package, or a virtual provided on the edge.
edge_type_met(ParentNode, Child, Type, node(ID, Child))
  :- requested_edge_type(ParentNode, Child, Type),
     attr("depends_on", ParentNode, node(ID, Child), Type).

edge_type_met(ParentNode, Virtual, Type, ProviderNode)
  :- requested_edge_type(ParentNode, Virtual, Type),
     attr("virtual_on_edge", ParentNode, ProviderNode, Virtual),
     attr("depends_on", ParentNode, ProviderNode, Type).

% Reused specs have no "depends_on" fact for the build type of their edges
edge_type_met(ParentNode, Child, "build", Hash)
  :- requested_edge_type(ParentNode, Child, "build"),
     attr("concrete_build_dependency", ParentNode, Child, Hash).

edge_type_met(ParentNode, Virtual, "build", Provider)
  :- requested_edge_type(ParentNode, Virtual, "build"),
     attr("virtual_on_build_edge", ParentNode, Provider, Virtual).

edge_type_met(ParentNode, Child, "build", Child)
  :- requested_edge_type(ParentNode, Child, "build"),
     attr("concrete_edge_has_also_build_type", ParentNode, Child).

edge_type_met(ParentNode, Virtual, "build", node(ID, Provider))
  :- requested_edge_type(ParentNode, Virtual, "build"),
     attr("virtual_on_edge", ParentNode, node(ID, Provider), Virtual),
     attr("concrete_edge_has_also_build_type", ParentNode, Provider).

edge_type_met(ParentNode, Child, Type) :- edge_type_met(ParentNode, Child, Type, _).

error(10, "{0} cannot have a '{2}' dependency on {1}", Parent, Child, Type)
  :- requested_edge_type(node(ID, Parent), Child, Type),
     not edge_type_met(node(ID, Parent), Child, Type).
