# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

import pytest

import spack.concretize
import spack.environment as ev
from spack.main import SpackCommand, SpackCommandError

graph = SpackCommand("graph")


@pytest.mark.db
@pytest.mark.usefixtures("mock_packages", "database")
def test_graph_ascii():
    """Tests spack graph --ascii"""
    graph("--ascii", "dt-diamond")


@pytest.mark.db
@pytest.mark.usefixtures("mock_packages", "database")
def test_graph_dot():
    """Tests spack graph --dot"""
    graph("--dot", "dt-diamond")


@pytest.mark.db
@pytest.mark.usefixtures("mock_packages", "database")
def test_graph_dot_hashes():
    """Tests that --long/--very-long control the hash in --dot node labels"""
    spec = spack.concretize.concretize_one("dt-diamond")
    no_hash = f'label="{spec.format("{name}{@version}")}"'
    short_hash = f'label="{spec.format("{name}{@version}{/hash:7}")}"'
    full_hash = f'label="{spec.format("{name}{@version}{/hash}")}"'

    none = graph("--dot", "dt-diamond")
    assert no_hash in none and short_hash not in none

    short = graph("--dot", "--long", "dt-diamond")
    assert short_hash in short and full_hash not in short

    full = graph("--dot", "--very-long", "dt-diamond")
    assert full_hash in full


@pytest.mark.db
@pytest.mark.usefixtures("mock_packages", "database")
def test_graph_static():
    """Tests spack graph --static"""
    graph("--static", "dt-diamond")


@pytest.mark.db
@pytest.mark.usefixtures("mock_packages", "database")
def test_graph_installed():
    """Tests spack graph --installed"""

    graph("--installed")

    with pytest.raises(SpackCommandError):
        graph("--installed", "dt-diamond")


@pytest.mark.db
@pytest.mark.usefixtures("mock_packages", "database")
def test_graph_deptype():
    """Tests spack graph --deptype"""
    graph("--deptype", "all", "dt-diamond")


def test_graph_no_specs(mock_packages):
    """Tests spack graph with no arguments"""

    with pytest.raises(SpackCommandError):
        graph()


@pytest.mark.db
@pytest.mark.usefixtures("mock_packages", "database")
def test_graph_after_context():
    """Tests that -A graphs only the given number of levels of dependencies"""
    out = graph("--dot", "-A", "1", "dt-diamond")

    assert 'label="dt-diamond@' in out
    assert 'label="dt-diamond-left@' in out
    assert 'label="dt-diamond-right@' in out
    # dt-diamond-bottom is two levels below dt-diamond
    assert "dt-diamond-bottom" not in out


@pytest.mark.db
@pytest.mark.usefixtures("mock_packages", "database")
def test_graph_after_context_zero_and_all():
    """Tests that -A 0 graphs only the matched spec, and -A all graphs all its dependencies"""
    out = graph("--dot", "-A", "0", "dt-diamond")
    assert 'label="dt-diamond@' in out
    assert "->" not in out

    default = graph("--dot", "dt-diamond")
    all_levels = graph("--dot", "-A", "all", "dt-diamond")
    assert sorted(default.splitlines()) == sorted(all_levels.splitlines())


@pytest.mark.db
@pytest.mark.usefixtures("mock_packages", "database")
def test_graph_before_context():
    """Tests that -B graphs only the given number of levels of dependents"""
    out = graph("--dot", "--installed", "-B", "1", "libelf")

    assert 'label="libelf@' in out
    # libdwarf and dyninst both depend directly on libelf
    assert 'label="libdwarf@' in out
    assert 'label="dyninst@' in out
    # callpath is two levels above libelf
    assert "callpath" not in out
    # dependencies are not followed unless -A or -C is given
    assert "compiler-wrapper" not in out


@pytest.mark.db
@pytest.mark.usefixtures("mock_packages", "database")
def test_graph_before_context_all():
    """Tests that -B all follows dependents up to the roots of the DAG"""
    out = graph("--dot", "--installed", "-B", "all", "libelf")

    assert 'label="libelf@' in out
    assert 'label="dyninst@' in out
    assert 'label="callpath@' in out
    assert 'label="mpileaks@' in out
    # externaltest is installed, but it is not a dependent of libelf
    assert "externaltest" not in out


@pytest.mark.db
@pytest.mark.usefixtures("mock_packages", "database")
def test_graph_context_both_directions():
    """Tests that -C follows dependents and dependencies at the same time"""
    out = graph("--dot", "--installed", "-C", "1", "libdwarf")

    assert 'label="libdwarf@' in out
    # one level down
    assert 'label="libelf@' in out
    # one level up
    assert 'label="dyninst@' in out
    # two levels up
    assert "callpath" not in out


@pytest.mark.db
@pytest.mark.usefixtures("mock_packages", "database")
def test_graph_context_ascii():
    """Tests that the ascii output is pruned to the selected subgraph too"""
    out = graph("--ascii", "--installed", "-C", "1", "libdwarf")

    assert "libdwarf" in out and "libelf" in out and "dyninst" in out
    assert "callpath" not in out


@pytest.mark.db
@pytest.mark.usefixtures("mock_packages", "database")
def test_graph_context_errors():
    """Tests the invalid combinations of the context options"""
    # the context options need a concrete DAG to walk
    with pytest.raises(SpackCommandError):
        graph("--static", "-A", "1", "dt-diamond")

    for invalid_level in ("-1", "some"):
        with pytest.raises(SpackCommandError):
            graph("--dot", "-A", invalid_level, "dt-diamond")


@pytest.mark.db
@pytest.mark.usefixtures("mock_packages", "database")
def test_graph_context_precedence():
    """Tests that -A and -B take precedence over -C, like in grep"""
    out = graph("--dot", "--installed", "-C", "1", "-A", "0", "libdwarf")
    assert 'label="dyninst@' in out
    assert "libelf" not in out

    out = graph("--dot", "--installed", "-B", "0", "-C", "1", "libdwarf")
    assert "dyninst" not in out
    assert 'label="libelf@' in out


@pytest.mark.db
@pytest.mark.usefixtures("mock_packages", "database")
def test_graph_before_context_warning():
    """Tests that we warn if dependents are requested, but there is no DB or env to search"""
    warning = "dependents are only searched among"

    assert warning in graph("-B", "1", "libelf")
    assert warning in graph("-C", "1", "libelf")
    assert warning not in graph("-A", "1", "libelf")
    assert warning not in graph("--installed", "-B", "1", "libelf")


def test_graph_context_in_environment(mutable_mock_env_path, mock_packages):
    """Tests that matches are graphed even if --deptype disconnects them from the env roots"""
    with ev.create("test") as e:
        e.add("dt-diamond")
        e.concretize()

        out = graph("--dot", "--deptype=link", "-A", "0", "compiler-wrapper")
        assert 'label="compiler-wrapper@' in out

        out = graph("--dot", "-B", "1", "dt-diamond-bottom")
        assert 'label="dt-diamond-left@' in out
        assert 'label="dt-diamond-right@' in out
