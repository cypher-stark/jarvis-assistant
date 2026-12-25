// Example JARVIS Desktop skill — loaded on demand as an ES module.
// API: mount(root, { cli, hudAction, post, notify, state, openApp })
export function mount(root, api) {
  root.innerHTML = `
    <div class="sk-console">
      <div class="sk-sub">QUICK COMMANDS · add your own in skills/</div>
      <div class="sk-grid">
        <button data-cmd="jarvis status">STATUS</button>
        <button data-cmd="jarvis compile">COMPILE</button>
        <button data-cmd="jarvis log 25">LOG</button>
        <button data-cmd="jarvis heal">HEAL</button>
        <button data-act="focus">FOCUS DESKTOP</button>
        <button data-act="toggle_wake_word">WAKE WORD</button>
      </div>
      <pre class="sk-out">Ready.</pre>
    </div>`;
  const out = root.querySelector(".sk-out");
  root.querySelectorAll("[data-cmd]").forEach((b) => b.addEventListener("click", async () => {
    out.textContent = "Running: " + b.dataset.cmd + "\n…";
    const r = await api.cli(b.dataset.cmd);
    out.textContent = "$ " + b.dataset.cmd + "\n" + (r.output || r.error || "");
  }));
  root.querySelectorAll("[data-act]").forEach((b) => b.addEventListener("click", async () => {
    const r = await api.hudAction(b.dataset.act);
    out.textContent = b.dataset.act + " → " + JSON.stringify(r);
  }));
}
