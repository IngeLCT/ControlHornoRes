"""Simulador local de las instrucciones PIO usadas y del tiempo modular.

No modela latencia real de IRQ, pads, SSR ni electricidad. Ejecuta el programa
PIO declarado en burst_fire.py; no sustituye su algoritmo por otro controlador.
"""
import sys
import types

TICKS_PERIOD = 1 << 30


class Clock:
    def __init__(self):
        self.now = 0
        self.masked = False
        self.pending = []
        self.machines = []

    def dispatch(self, handler, arg):
        if handler:
            if self.masked:
                self.pending.append((handler, arg))
            else:
                handler(arg)

    def advance(self, delta):
        end = self.now + delta
        while self.now < end:
            active = [s for s in self.machines if s.running]
            if not active:
                self.now = end
                break
            # Pruebas usan una SM. Acelerar vueltas que no cambian la salida.
            sm = active[0]
            remaining = end - self.now
            if sm.pc == 0 and not sm.fifo and sm.y > 0:
                count = min(remaining // 5, sm.y)
                if count:
                    sm.y -= count
                    self.now += count * 5
                    continue
            if sm.pc == 5 and sm.x > 0:
                count = min(remaining, sm.x)
                sm.x -= count
                self.now += count
                continue
            if sm.pc == 12:  # Enclavamiento hardware.
                self.now = end
                break
            self.now += 1
            sm.step()

    def ticks_us(self):
        return self.now % TICKS_PERIOD

    def ticks_diff(self, a, b):
        return (a - b + TICKS_PERIOD // 2) % TICKS_PERIOD - TICKS_PERIOD // 2

    def disable_irq(self):
        prior = self.masked
        self.masked = True
        return prior

    def enable_irq(self, prior):
        self.masked = prior
        if not prior:
            pending, self.pending = self.pending, []
            for callback, arg in pending:
                callback(arg)


class PIO:
    OUT_LOW = 0
    SHIFT_RIGHT = 1
    SHIFT_LEFT = 0
    JOIN_NONE = 0
    JOIN_TX = 1
    JOIN_RX = 2


def assembler(**kwargs):
    def decorate(function):
        code, labels = [], {}
        def emit(name):
            def instruction(*args):
                code.append((name, args))
            return instruction
        bindings = {name: emit(name) for name in ("set", "pull", "mov", "jmp", "out", "irq")}
        bindings.update({name: name for name in ("x", "y", "osr", "pins", "noblock", "not_x", "x_dec", "y_dec")})
        bindings.update(wrap_target=lambda: None, wrap=lambda: None,
                        label=lambda label: labels.update({label: len(code)}),
                        rel=lambda index: index)
        old = dict(function.__globals__)
        function.__globals__.update(bindings)
        try:
            function()
        finally:
            for key in bindings:
                if key in old:
                    function.__globals__[key] = old[key]
                else:
                    function.__globals__.pop(key, None)
        return code, labels, kwargs
    return decorate


def install():
    clock = Clock()
    pins = {}

    class Pin:
        OUT, IN, PULL_UP, PULL_DOWN = 1, 0, 2, 3
        IRQ_RISING, IRQ_FALLING = 1, 2

        def __new__(cls, number, *args, **kwargs):
            if number not in pins:
                pin = super().__new__(cls)
                pin.level = 0
                pin.handler = None
                pin.history = []
                pin.number = number
                pins[number] = pin
            return pins[number]

        def __init__(self, number, mode=None, pull=None, value=None):
            if value is not None:
                self.write(value)
            elif pull == self.PULL_UP:
                self.level = 1

        def write(self, value):
            if value != self.level:
                self.level = value
                self.history.append((clock.now, value))

        def value(self, value=None):
            if value is not None:
                self.write(value)
            return self.level

        def irq(self, handler=None, trigger=3, hard=False):
            self.handler = handler
            self.trigger = trigger
            self.hard = hard

        def edge(self, level):
            old = self.level
            self.level = level
            if old != level and self.trigger & (1 if level else 2):
                clock.dispatch(self.handler, self)

    class StateMachine:
        def __init__(self, number):
            self.running = False
            self.handler = None
            self.fifo = []
            clock.machines.append(self)

        def init(self, program, **kwargs):
            self.code, self.labels, self.config = program
            self.output = kwargs["out_base"]
            self.running = False
            self.fifo = []
            self.pc = self.x = self.y = self.osr = 0
            self.output.write(0)

        def irq(self, handler=None, hard=False):
            self.handler = handler

        def active(self, value=None):
            if value is not None:
                self.running = bool(value)
            return self.running

        def exec(self, instruction):
            assert instruction == 0xE000
            self.output.write(0)

        def tx_fifo(self):
            return len(self.fifo)

        def put(self, word):
            assert 0 < word < (1 << 30), "Palabra debe caber en small int MicroPython"
            assert len(self.fifo) < 4, "put bloquearia en hardware"
            self.fifo.append(word)

        def step(self):
            name, args = self.code[self.pc]
            next_pc = self.pc + 1
            if name == "set":
                dest, value = args
                if dest == "pins":
                    self.output.write(value)
                else:
                    setattr(self, dest, value)
            elif name == "pull":
                self.osr = self.fifo.pop(0) if self.fifo else self.x
            elif name == "mov":
                setattr(self, args[0], getattr(self, args[1]))
            elif name == "jmp":
                take = True
                if len(args) == 2:
                    cond = args[0]
                    if cond == "not_x":
                        take = self.x == 0
                    else:
                        register = "x" if cond == "x_dec" else "y"
                        value = getattr(self, register)
                        take = value != 0
                        setattr(self, register, (value - 1) & 0xffffffff)
                if take:
                    next_pc = self.labels[args[-1]]
            elif name == "out":
                dest, bits = args
                value = self.osr & ((1 << bits) - 1)
                self.osr >>= bits
                if dest == "pins":
                    self.output.write(value)
                else:
                    setattr(self, dest, value)
            elif name == "irq":
                # PC se actualiza antes del callback, que puede parar la SM.
                self.pc = next_pc
                clock.dispatch(self.handler, self)
                return
            else:
                raise AssertionError(name)
            self.pc = next_pc % len(self.code)

    machine = types.ModuleType("machine")
    machine.Pin = Pin
    machine.disable_irq = clock.disable_irq
    machine.enable_irq = clock.enable_irq
    rp2 = types.ModuleType("rp2")
    rp2.PIO = PIO
    rp2.StateMachine = StateMachine
    rp2.asm_pio = assembler
    rp2.asm_pio_encode = lambda instruction, sideset: 0xE000
    micropython = types.ModuleType("micropython")
    micropython.alloc_emergency_exception_buf = lambda size: None
    sys.modules.update(machine=machine, rp2=rp2, micropython=micropython)
    import time
    time.ticks_us = clock.ticks_us
    time.ticks_diff = clock.ticks_diff
    sys.modules.pop("burst_fire", None)
    import burst_fire
    return clock, pins, burst_fire.BurstFireController
