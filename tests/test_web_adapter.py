"""In the browser: which adapter to use on a machine with two GPUs.

Chromium on Linux can give an adapter that cannot draw to a canvas: the first
canvas texture loses its device. CI has no such machine, so the browser is faked.
"""

import sys

import pytest

import wgpudawn as wgpu

if sys.platform != "emscripten":
    pytest.skip("Browser only", allow_module_level=True)

from pyodide.code import run_js
from wgpudawn.backends.dawn import _helpers

# Replaces what the check uses. The requests of the check itself get a fake
# adapter; those of wgpudawn (which have a featureLevel) get the real one.
FAKE_BROWSER = """
(userAgent, broken) => {
  const gpu = navigator.gpu;
  const saved = ['navigator', 'OffscreenCanvas'].map((name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)]);
  const log = { asked: [], used: [] };
  const fakeDevice = (lost) => ({
    lost: lost ? Promise.resolve({ message: 'fake' }) : new Promise(() => {}),
    createCommandEncoder: () => ({ beginRenderPass: () => ({ end() {} }), finish() {} }),
    queue: { submit() {}, onSubmittedWorkDone: () => new Promise((resolve) => setTimeout(resolve, 5)) },
    destroy() {},
  });
  const fakeGpu = {
    getPreferredCanvasFormat: () => 'bgra8unorm',
    requestAdapter: (options = {}) => {
      if (options.featureLevel) { log.used.push(options.powerPreference); return gpu.requestAdapter(options); }
      log.asked.push(options.powerPreference);
      return Promise.resolve({ requestDevice: async () => fakeDevice(broken.includes(options.powerPreference)) });
    },
  };
  const define = (name, value) => Object.defineProperty(globalThis, name, { value, configurable: true, writable: true });
  define('navigator', { userAgent, gpu: fakeGpu });
  define('OffscreenCanvas', class {
    getContext() { return { configure() {}, getCurrentTexture: () => ({ createView() {} }) }; }
  });
  log.restore = () => {
    for (const [name, descriptor] of saved) {
      if (descriptor) Object.defineProperty(globalThis, name, descriptor); else delete globalThis[name];
    }
  };
  return log;
}
"""

LINUX = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/159.0.0.0"
ANDROID = "Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 Chrome/159.0.0.0"
WINDOWS = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/159.0.0.0"
HIGH, LOW = "high-performance", "low-power"


@pytest.fixture
def browser(monkeypatch):
    from pyodide.ffi import to_js

    monkeypatch.setattr(_helpers, "_web_power_preferences", {})
    logs = []

    def fake(user_agent, broken):
        logs.append(run_js(FAKE_BROWSER)(user_agent, to_js(broken)))
        return logs[-1]

    yield fake
    for log in logs:
        log.restore()


@pytest.mark.parametrize(
    "user_agent, broken, wanted, asked, used",
    [
        (LINUX, [], None, [HIGH], HIGH),
        (LINUX, [HIGH], None, [HIGH, LOW], LOW),
        (LINUX, [HIGH], HIGH, [HIGH, LOW], LOW),
        (LINUX, [HIGH], LOW, [LOW], LOW),
        (LINUX, [LOW], LOW, [LOW, HIGH], HIGH),
        # None works, e.g. software rendering: what was asked for
        (LINUX, [HIGH, LOW], None, [HIGH, LOW], HIGH),
        # Other systems are not checked
        (ANDROID, [HIGH], None, [], HIGH),
        (WINDOWS, [HIGH], None, [], HIGH),
    ],
)
def test_adapter_that_can_present(browser, user_agent, broken, wanted, asked, used):
    log = browser(user_agent, broken)
    for _ in range(2):  # the check is done once
        adapter = wgpu.gpu.request_adapter_sync(power_preference=wanted)
        assert isinstance(adapter, wgpu.GPUAdapter)
    assert log.asked.to_py() == asked
    assert log.used.to_py() == [used, used]
