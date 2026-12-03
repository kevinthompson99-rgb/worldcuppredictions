import json
import re
import shutil
import subprocess
import textwrap

import pytest

from tests.test_predictor_paste import env, _login  # noqa: F401


def _page(app):
    return _login(app, "admin").get("/notifications/settings").get_data(as_text=True)


def test_button_css_has_no_sticky_touch_styles(env):  # noqa: F811
    app, _ = env
    html = _page(app)
    css = html[html.index(".btn.notifications-toggle {"):]
    assert "-webkit-tap-highlight-color: transparent" in css
    assert "@media (hover: hover)" in css
    # Any :hover rule sits inside the hover media query, and none paints the button white.
    outside = css.split("@media (hover: hover)")[0]
    assert ":hover:not" not in outside
    assert "#fff" not in css.lower().split("</style>")[0]
    assert "btn-outline-light" not in html and "btn-accent btn-lg notifications-toggle" not in html
    assert 'data-state="idle"' in html


def _push_script(html):
    start = html.index("var VAPID_PUBLIC_KEY")
    start = html.rindex("<script>", 0, start) + len("<script>")
    return html[start:html.index("</script>", start)]


HARNESS = textwrap.dedent("""
    const vm = require('vm');
    const script = require('fs').readFileSync(0, 'utf8');
    const scenario = process.argv[1];
    function el() { return { hidden: true, textContent: '', dataset: {}, disabled: false, blurred: 0,
      classList: { toggle() {}, add() {}, remove() {} }, blur() { this.blurred++; },
      addEventListener(t, f) { this.click = f; } }; }
    const els = {}; ['js-push-unsupported','js-push-denied','js-push-controls','js-push-toggle','js-push-error']
      .forEach(id => els[id] = el());
    const store = {};
    const permission = { reject: () => Promise.reject(new Error('boom')), dismissed: () => Promise.resolve('default'),
      denied: () => Promise.resolve('denied'), ok: () => Promise.resolve('granted') }[scenario];
    const sandbox = { console: { log() {}, error() {} },
      document: { getElementById: id => els[id] },
      localStorage: { getItem: k => store[k] || null, setItem: (k, v) => { store[k] = v; } },
      navigator: { serviceWorker: { ready: Promise.resolve({ pushManager: { subscribe: () => Promise.resolve({
        endpoint: 'e', toJSON: () => ({ endpoint: 'e', keys: { p256dh: 'p', auth: 'a' } }) }), getSubscription: () => Promise.resolve(null) } }) } },
      Notification: { permission: 'default', requestPermission: permission },
      fetch: () => Promise.resolve({ ok: true }), atob: s => Buffer.from(s, 'base64').toString('binary'),
      Uint8Array, PushManager: function () {}, Error, String, Promise };
    sandbox.window = sandbox;
    vm.createContext(sandbox);
    vm.runInContext(script, sandbox);
    const btn = els['js-push-toggle'];
    (async () => {
      await btn.click();
      await new Promise(r => setTimeout(r, 20));
      console.log(JSON.stringify({ state: btn.dataset.state, disabled: btn.disabled, text: btn.textContent,
        error: els['js-push-error'].textContent, errorHidden: els['js-push-error'].hidden,
        deniedShown: !els['js-push-denied'].hidden, blurred: btn.blurred > 0 }));
    })();
""")


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("scenario,state,error,denied", [
    ("reject", "idle", "Subscribe failed: boom", False),     # request throws
    ("dismissed", "idle", "Permission not granted", False),  # prompt dismissed
    ("denied", "idle", "", True),                            # permission denied
    ("ok", "enabled", "", False),                            # success
])
def test_button_always_resets_after_the_request(env, scenario, state, error, denied):  # noqa: F811
    app, _ = env
    script = _push_script(_page(app)).replace("{{", "{{")
    out = subprocess.run(["node", "-e", HARNESS, scenario], input=script, text=True, capture_output=True, timeout=30)
    assert out.returncode == 0, out.stderr
    result = json.loads(out.stdout.strip().splitlines()[-1])
    assert result["disabled"] is False and result["state"] == state and result["blurred"] is True
    assert result["text"] != "Working…"
    assert error in result["error"]
    assert result["deniedShown"] is denied
