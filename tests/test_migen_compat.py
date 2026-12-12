"""designs/_shared/migen_compat.py finds the name a migen object is given, on the Python that runs this test.

migen names a clock domain and a signal after the variable or attribute it is stored in, read from the caller's
bytecode, which changes with every Python (#373: on 3.14 no ClockDomain could be named and no gateware built). So CI
runs this on each Python the builds may use. migen itself is not needed: a stand-in takes the patch.
"""

import importlib.util
import pathlib
import sys
import types

import pytest

COMPAT = pathlib.Path(__file__).resolve().parent.parent / "designs/_shared/migen_compat.py"


@pytest.fixture
def tracer(monkeypatch):
    """The `migen.fhdl.tracer` stand-in after migen_compat patched it."""
    names = ("migen", "migen.fhdl", "migen.fhdl.tracer")
    modules = [types.ModuleType(name) for name in names]
    for parent, child, name in zip(modules, modules[1:], ("fhdl", "tracer")):
        setattr(parent, name, child)
    for name, module in zip(names, modules):
        monkeypatch.setitem(sys.modules, name, module)
    spec = importlib.util.spec_from_file_location("migen_compat_under_test", COMPAT)
    spec.loader.exec_module(importlib.util.module_from_spec(spec))
    return modules[-1]


@pytest.fixture
def Thing(tracer):
    """A class that names itself as migen's ClockDomain does."""

    class Thing:
        def __init__(self, name=None):
            self.name = tracer.get_obj_var_name(name)

    return Thing


pytestmark = pytest.mark.skipif(sys.version_info < (3, 11), reason="the patch is for Python 3.11 and newer")


class Holder:
    """What gateware does with `self`."""


def test_an_attribute_of_self_names_its_object(Thing):
    class Module:
        def __init__(self):
            self.cd_sys = Thing()
            self._cd_por = Thing()
            self.sub = Holder()
            self.sub.cd_usb = Thing()

    m = Module()
    assert (m.cd_sys.name, m._cd_por.name, m.sub.cd_usb.name) == ("cd_sys", "cd_por", "cd_usb")


def test_a_local_variable_names_its_object_also_with_another_statement_on_its_line(Thing):
    # 3.13 joins the store with the load after it when both are on one line: text, as the formatter splits the line
    source = "def build(Thing):\n    clk = Thing(); rst = Thing(); n = 1\n    led = Thing(); use = led\n"
    source += "    return clk.name, rst.name, led.name, n, use\n"
    scope = {}
    exec(source, scope)
    assert scope["build"](Thing)[:3] == ("clk", "rst", "led")


def test_a_local_variable_used_by_the_next_line_names_its_object(Thing):
    names = []
    first = Thing()
    names.append(first.name)
    second = Thing()
    third = second
    names.append(third.name)
    assert names == ["first", "second"]


def test_a_closure_variable_names_its_object(Thing):
    shared = Thing()

    def inner():
        return shared

    assert inner().name == "shared"


def test_the_first_of_two_targets_names_the_object(Thing):
    h = Holder()
    h.a = h.b = Thing()
    assert h.a is h.b and h.a.name == "a"


def test_the_first_of_two_local_targets_names_the_object(Thing):
    one = two = Thing()
    assert one is two and one.name == "one"


def test_a_call_with_keyword_arguments_is_named_and_one_around_it_names_nothing(Thing):
    """LiteX nests bridges so (soc.py add_csr_bridge): named on one Python and not on another, the netlists differ."""

    def outer(*args, **kwargs):
        return [*args, *kwargs.values()]

    h = Holder()
    h.own = Thing(name=None)
    h.plain = outer(Thing())
    h.keyword = outer(Thing(), bus=Thing())
    assert h.own.name == "own" and h.plain[0].name == "plain"
    assert [t.name for t in h.keyword] == [None, None]


def test_an_object_in_a_list_is_named_after_the_list(Thing):
    h = Holder()
    h.leds = [Thing(), Thing()]
    assert [t.name for t in h.leds] == ["leds", "leds"]


def test_a_given_name_is_kept(Thing):
    h = Holder()
    h.cd = Thing("sys")
    assert h.cd.name == "sys"


def test_an_object_that_is_stored_nowhere_has_no_name(Thing):
    def returned():
        return Thing()

    h = Holder()
    h.by_index = {}
    h.by_index[3] = Thing()
    assert returned().name is None and h.by_index[3].name is None
