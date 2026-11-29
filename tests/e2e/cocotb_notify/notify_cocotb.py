"""The cocotb bridge of the notify core: a subscriber gets the item the
core gives at edge i, out of reset at edge 3, which is i - 3, after that
edge. Prints "R <items> bad <n>" after the last edge, before that edge's
item arrives."""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge
from cocotb.utils import get_sim_time

from own_bridge import own_bridge


@cocotb.test()
async def run(dut):
    dut.rst.value = 1
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    b = own_bridge(dut.core, dut.clk)
    got = []
    b.seen_subscribe(lambda item: got.append((get_sim_time(), item)))
    edges = []
    for i in range(15):
        await RisingEdge(dut.clk)
        edges.append(get_sim_time())
        if i == 2:
            dut.rst.value = 0
    bad = sum(1 for t, item in got if t not in edges or item != edges.index(t) - 3)
    print("R " + " ".join(str(item) for _, item in got) + f" bad {bad}")
