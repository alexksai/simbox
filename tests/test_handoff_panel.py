"""Run the shipped console script with an in-flight request across logout."""

from __future__ import annotations

import os
import shutil
import subprocess

import pytest

from simbox.deploy.ui import CONSOLE_HTML

NODE = shutil.which("node")


def test_logout_discards_late_handoff_response() -> None:
    if not NODE:
        pytest.skip("Node.js needed to run the console script")
    script = CONSOLE_HTML.split("<script>", 1)[1].split("</script>", 1)[0]
    setup = """
const assert = require("node:assert/strict");
const fields = new Map();
function field(id) {
  if (!fields.has(id)) fields.set(id, {
    options: [], classList: {add(){}, remove(){}}, removeAttribute(){},
    addEventListener(type, callback) { this[type] = callback; },
    querySelectorAll() { return [field("handoff-key")]; }
  });
  return fields.get(id);
}
global.document = {getElementById: field};
let finish;
const success = data => ({status: 200, ok: true, json: async () => data});
global.fetch = url => {
  if (url === "/api/auth/logout") return Promise.resolve(success({ok:true}));
  return new Promise(resolve => {
    if (url === "/api/mesh/handoff") finish = resolve;
  });
};
"""
    exercise = """
(async () => {
  const key = field("handoff-key"), op = field("handoff-op"), after = field("handoff-after");
  op.value = "op-demo";
  key.value = "one-use-input";
  after.valueAsNumber = 1;
  const resume = () => field("handoff").click({target:{dataset:{action:"events"}}});
  const first = resume();
  finish(success({result: {
    request: {op_id:"op-demo", project_id:"demo", target_id:"counter"},
    state:"uncertain", cleanup:"idle", cursor:5, gap:true, events:[]
  }}));
  await first;
  assert.match(field("handoff-result").textContent, /uncertain/);
  assert.match(field("handoff-result").textContent, /history gap/);
  assert.equal(after.value, 5);
  key.value = "next-credential";
  after.valueAsNumber = 5;
  const pending = resume();
  assert.equal(key.value, "");
  await field("btn-logout").click();
  finish(success({result: {
    request: {op_id:"op-demo", project_id:"demo", target_id:"counter"},
    state:"completed", cleanup:"completed", cursor:6, events:[]
  }}));
  await pending;
  assert.equal(field("handoff-result").textContent, "");
  assert.equal(key.disabled, false);
  assert.equal(op.value, "");
  assert.equal(after.value, "0");
  console.log("passed");
})().catch(error => {console.error(error); process.exitCode = 1;});
"""
    result = subprocess.run(
        [NODE, "-"],
        input=setup + script + exercise,
        text=True,
        capture_output=True,
        timeout=10,
        env={**os.environ, "LC_ALL": "C"},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "passed"
