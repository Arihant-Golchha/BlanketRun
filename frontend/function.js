
const API = "https://gxoddzrlxqcjawfwnwr6gs2evq0upnvl.lambda-url.ap-south-1.on.aws";
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const say = t => { $("#msg").textContent = t; };

async function api(path, opts) {
  const r = await fetch(API + path, { headers: {"Content-Type":"application/json"}, ...opts });
  if (!r.ok) throw new Error((await r.text()) || r.status);
  return r.json();
}

async function load() {
  const t = encodeURIComponent($("#ft").value.trim() || "blanket");
  const k = $("#fk").value ? "&kind=" + $("#fk").value : "";
  try {
    const items = (await api(`/items?itemType=${t}${k}`)).filter(i => 
        {
            if (i.status !== "fulfilled") return true;
            
            const fulfilledAt = new Date(i.fulfilledAt).getTime();
            const now = Date.now();

            return now - fulfilledAt < 24*60*60*1000;
        });
    $("#list").innerHTML = items.length ? items.map(render).join("") : '<div class="meta">Nothing yet.</div>';
  } catch (e) { say("Load failed: " + e.message); }
}

function render(i) {
  return `<div class="card st-${esc(i.status)}" id="c-${esc(i.pk)}">
    <span class="badge ${esc(i.kind)}">${i.kind === "request" ? "NEEDS" : "OFFERS"}</span>
    <b> ${esc(i.title)}</b> &times;${esc(i.quantity)}
    <div class="meta">${esc(i.itemType)} · ${esc(i.location)} · ${esc(i.status)} · ${esc(new Date(i.createdAt).toLocaleString())}</div>
    <div>${esc(i.description)}</div>
    <div class="meta">Contact: ${esc(i.contact)}</div>
    <div class="actions">
      <button class="sec" data-m="${esc(i.pk)}">Find matches</button>
      <button class="sec"
    data-s="${esc(i.pk)}"
    data-v="matched"
    data-current="${esc(i.status)}">
    Mark matched
</button>

<button class="sec"
    data-s="${esc(i.pk)}"
    data-v="fulfilled"
    data-current="${esc(i.status)}">
    Mark fulfilled
</button>
</div>
    <div class="mbox"></div>
  </div>`;
}

$("#f").addEventListener("submit", async e => {
  e.preventDefault();
  const d = Object.fromEntries(new FormData(e.target));
  d.quantity = parseInt(d.quantity, 10);
  try {
    await api("/items", { method: "POST", body: JSON.stringify(d) });
    say("Posted."); e.target.reset(); e.target.itemType.value = d.itemType;
    $("#ft").value = d.itemType; load();
  } catch (err) { say("Post failed: " + err.message); }
});

$("#go").addEventListener("click", load);

$("#list").addEventListener("click", async e => {
  const b = e.target.closest("button"); if (!b) return;
  try {
    if (b.dataset.s) {
    await api("/items/" + encodeURIComponent(b.dataset.s), {
        method: "PATCH",
        body: JSON.stringify({
            status: b.dataset.v,
            expectedStatus: b.dataset.current
        })
    });

    load();
} else if (b.dataset.m) {
      const ms = await api("/matches/" + encodeURIComponent(b.dataset.m));
      const box = b.closest(".card").querySelector(".mbox");
      box.innerHTML = ms.length
        ? '<div class="matches"><b>Matches</b>' + ms.map(m => `<div class="meta">${esc(m.title)} ×${esc(m.quantity)} · ${esc(m.location)} · ${esc(m.contact)}</div>`).join("") + "</div>"
        : '<div class="meta">No matches yet.</div>';
    }
  } catch (err) { say("Action failed: " + err.message); }
});

load();