(() => {
    "use strict";
    const staff = !!document.getElementById("careAdmin");
    const root = staff ? document.getElementById("careAdmin") : document.createElement("dialog");
    const $ = id => root.querySelector("#lc-" + id);
    const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;"
    } [c]));
    const clock = n => new Date(n * 1000).toLocaleString("id-ID", {
        day: "numeric",
        month: "short",
        hour: "2-digit",
        minute: "2-digit"
    });
    const states = {
        bot: "Dilayani bot",
        queue: "Menunggu admin",
        active: "Ditangani",
        waiting: "Menunggu pelanggan",
        done: "Selesai",
        archive: "Arsip"
    };
    const btn = (act, title, value = "", cls = "") => `<button type="button" data-act="${act}" data-val="${esc(value)}" class="${cls}">${esc(title)}</button>`;
    const choices = (list, selected) => Object.entries(list).map(([key, label]) => `<option value="${esc(key)}" ${selected===key?"selected":""}>${esc(label)}</option>`).join("");
    let scope = staff ? "live" : trialStore ? "trial" : "live";
    let id = "",
        seen = 0,
        serial = 0,
        busy = false,
        state, ws, watch = "",
        lastCount, editing = false,
        sound, orderId = "",
        flow = 0;
    const endpoint = () => staff ? "/admin/api/care" : "/api/care";
    const visible = () => staff ? root.style.display !== "none" : root.open;
    if (!staff) {
        window.careGuest = () => {
            let key = shopStorage.getItem("care-v1");
            if (!key) {
                key = Array.from(crypto.getRandomValues(new Uint8Array(32)), b => b.toString(16).padStart(2, "0")).join("");
                shopStorage.setItem("care-v1", key);
            }
            return key;
        };
        document.body.append(root);
        root.setAttribute("aria-label", "LIXAFA Care");
        document.body.insertAdjacentHTML("beforeend", `<button type="button" class="lc-launch" data-care-open aria-label="Buka LIXAFA Care"><svg width="25" height="25" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round"><path d="M4 16a9 9 0 1 1 5 4L3 21z"/><path d="M8 10h8m-8 4h5"/></svg><span>Care</span><b data-care-count></b></button>`);
        document.addEventListener("click", event => {
            const trigger = event.target.closest("[data-care-open]");
            if (!trigger) return;
            event.preventDefault();
            const open = () => {
                root.showModal();
                select("", trigger.dataset.careOpen || "");
            };
            const modal = trigger.closest(".modal");
            if (modal) {
                modal.addEventListener("hidden.bs.modal", open, {
                    once: true
                });
                bootstrap.Modal.getInstance(modal).hide();
            } else open();
        });
        window.addEventListener("care-reset", () => {
            flow++;
            serial++;
            id = "";
            seen = 0;
            state = null;
            root.close();
            ws?.close();
            watch = "";
            notify(0);
            $("compose").reset();
            $("list").textContent = "";
            $("log").textContent = "";
        });
        if (location.hash === "#bantuan") setTimeout(() => document.querySelector(".lc-launch").click(), 100);
    } else {
        window.loadCare = () => {
            if (!ensurePermission("care:manage")) return;
            hideWorkspace();
            setActiveMenu("nav-care");
            byId("page-title").innerText = "LIXAFA Care";
            root.style.display = "flex";
            select("");
        };
    }
    root.classList.add("lc");
    root.innerHTML = `
<div class="lc-head">
 ${staff?"":btn("back","‹","","lc-back")}
 <img src="/web/lixafa.webp" width="34" height="34" alt="">
 <div><strong id="lc-name">LIXAFA Care</strong><small id="lc-status">Menghubungkan…</small></div>
 ${staff?`<select aria-label="Antrean" id="lc-scope"><option value="live">Toko asli</option><option value="trial">Mode uji</option></select>${btn("sound","Suara mati")}${btn("stats","Statistik")}${btn("settings","Atur bot")}`:btn("exit","×","","lc-close")}
</div>
<div id="lc-error" role="alert"></div>
<section id="lc-extra" hidden></section>
<div id="lc-layout" class="lc-grid">
 <aside id="lc-inbox">
  ${staff?`<input id="lc-find" placeholder="Cari nama atau pesanan" aria-label="Cari chat"><select id="lc-filter" aria-label="Status chat">${choices({all:"Semua chat",unread:"Belum dibaca",mine:"Ditugaskan ke saya",...states})}</select>`:""}
  <div id="lc-list"></div>
 </aside>
 <main class="lc-chat">
  <div id="lc-context"></div>
  <div id="lc-log" role="log" aria-label="Percakapan"></div>
  <div id="lc-actions"></div>
  <form id="lc-compose">
    <div id="lc-tools"></div>
    <div class="lc-send">
     <input type="file" accept="image/jpeg,image/png,image/webp" id="lc-file" hidden>
     <button type="button" data-act="attach" aria-label="Lampirkan gambar">＋</button>
     <textarea id="lc-input" rows="1" maxlength="1500" aria-label="Pesan" placeholder="Tulis pesan…"></textarea>
     <button class="lc-gold" type="submit">Kirim</button>
    </div>
    <small id="lc-hint">Jangan kirim PIN, OTP, kata sandi atau data kartu.</small>
  </form>
 </main>
 ${staff?'<aside id="lc-detail"></aside>':""}
</div>`;
    const err = e => {
        $("error").textContent = e?.message || e || "";
    };
    async function request(path = "", body, method = "GET", image = false) {
        const headers = staff ? {
            token
        } : {
            ...orderAccessHeaders(orderId),
            "X-Care-Guest": window.careGuest()
        };
        if (body) headers["Content-Type"] = "application/json";
        const r = await fetch(endpoint() + path + (path.includes("?") ? "&" : "?") + "scope=" + scope, {
            headers,
            method,
            body: body ? JSON.stringify(body) : undefined,
            cache: "no-store",
            redirect: "error"
        });
        if (image && r.ok) return r.blob();
        const data = await r.json().catch(() => null);
        if (!r.ok || !data) throw Error(typeof data?.detail === "string" ? data.detail : r.status === 422 ? "Periksa isian dan panjang teks." : r.status === 429 ? "Tunggu sebentar sebelum mencoba lagi." : "Care belum tersambung. Coba muat ulang.");
        return data;
    }

    function subscribe(key) {
        if (!window.WebSocket || watch === key && ws?.readyState < 2) return;
        ws?.close();
        watch = key;
        const socket = ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/care/events");
        socket.onopen = () => socket.send(key);
        socket.onmessage = e => {
            if (e.data === "change" && !document.hidden) refresh();
        };
    }

    function renderList() {
        let list = state.threads;
        if (staff) {
            const q = $("find").value.trim().toLowerCase(),
                f = $("filter").value;
            list = list.filter(t => (f === "all" || t.stage === f || f === "unread" && t.unread || f === "mine" && t.agent === state.me) && [t.label, t.topic, t.oid].join(" ").toLowerCase().includes(q));
            list.sort((a, b) => b.priority - a.priority || Number(b.stage === "queue") - Number(a.stage === "queue"));
        }
        $("list").innerHTML = (staff ? "" : '<h3>Riwayat percakapan</h3>') + (list.map(t => `<button type="button" class="lc-thread ${t.id===id?"lc-selected":""}" data-act="select" data-val="${esc(t.id)}">
 <strong>${t.priority&&staff?"★ ":""}${esc(staff?t.label:t.topic)} ${t.unread?'<i aria-label="Belum dibaca"></i>':""}</strong>
 <small>${esc(t.oid||(staff?t.topic:""))}</small><span>${esc(states[t.stage])}</span><small>${clock(t.updated)}${staff&&t.agent?" · "+esc(t.agent):""}</small></button>`).join("") || "<small>Belum ada percakapan di sini.</small>");
    }

    function home() {
        const c = state.config;
        return `<div class="lc-intro"><small>${scope==="trial"?"MODE UJI · DATA TERPISAH":"ASISTEN OTOMATIS"}</small><h2>${esc(c.welcome)}</h2>
 <p>${state.outside?"Admin sedang di luar jam layanan. Pesan tetap bisa dikirim.":"Pilih topik atau tulis pertanyaanmu."}</p></div>
 <div class="lc-topics">${btn("order","Cek status pesanan")}${c.rules.map(x=>btn("ask",x,x)).join("")}${btn("ask","Hubungi admin","Hubungi admin","lc-gold")}</div>`;
    }

    function render() {
        const c = state.config,
            t = state.current;
        const transfer = $("transfer")?.value;
        $("name").textContent = staff ? "Kotak masuk" : c.name;
        $("status").textContent = (scope === "trial" ? "Mode uji · " : "") + (t ? states[t.stage] + (t.agent ? " · " + t.agent : "") : staff ? state.threads.filter(i => i.stage === "queue").length + " menunggu admin" : "Asisten otomatis");
        root.classList.toggle("lc-open", !!t);
        $("inbox").hidden = !staff && !!t;
        $("compose").hidden = staff && !t || !!t && ["done", "archive"].includes(t.stage);
        renderList();
        if (staff) {
            root.querySelector('[data-act=settings]').hidden = !state.owner;
            $("detail").innerHTML = "";
        }
        if (!t) {
            $("context").innerHTML = "";
            $("actions").innerHTML = "";
            $("tools").innerHTML = "";
            if (!orderId) $("log").innerHTML = staff ? '<div class="lc-intro"><h2>Pilih percakapan</h2><p>Gunakan filter Menunggu admin untuk mulai melayani.</p></div>' : home();
            return;
        }
        const closed = ["done", "archive"].includes(t.stage),
            mine = state.me === t.agent;
        const controls = staff ? `${btn("back","‹ Antrean")}${!closed&&!mine?btn("claim","Ambil alih","","lc-gold"):""}${btn("detail","Detail")}` : "";
        $("context").innerHTML = `<div class="lc-row">${controls}<strong>${esc(staff?t.label:t.topic)}</strong>${closed?btn("reopen","Buka lagi"):btn("close","Selesai")}</div>` +
            (t.oid ? `<small>${esc(t.oid)}${!staff&&state.order?" · "+esc(state.order.product)+" · Rp"+Number(state.order.amount).toLocaleString("id-ID"):""}</small>` : "");
        const log = $("log"),
            stick = log.scrollHeight - log.clientHeight - log.scrollTop < 70;
        const messages = state.messages.map(m => {
            const own = staff ? m.kind === "staff" : m.kind === "user";
            const read = (staff ? t.user_seen : t.staff_seen) >= m.seq;
            return `<div class="lc-msg ${own?"lc-own":""} lc-${esc(m.kind)}">
    <small>${esc(m.kind==="note"?"Catatan internal · "+m.author:m.author)}</small>
    <div>${esc(m.body)}</div>${m.attached?btn("picture","Lihat gambar",m.seq):""}
    ${!staff&&!closed&&m.kind==="order"?btn("order","Pilih pesanan"):""}
    ${!staff&&m.kind==="promo"&&scope==="live"?'<a href="/promo/latest">Lihat promo →</a>':""}
    <small>${clock(m.sent)}${own?(read?" · Dibaca":" · Terkirim"):""}</small></div>`;
        }).join("");
        if (log.dataset.content !== messages) {
            const first = log.dataset.thread !== id;
            log.innerHTML = messages;
            log.dataset.content = messages;
            log.dataset.thread = id;
            if (first || stick) log.scrollTop = log.scrollHeight;
        }
        $("actions").innerHTML = closed ? (t.rating ? "Penilaian " + t.rating + "/5" : staff ? "" : 'Nilai layanan ' + [1, 2, 3, 4, 5].map(n => btn("rate", n + "★", n)).join("")) :
            !staff && t.stage === "bot" ? btn("ask", "Hubungi admin", "Hubungi admin") + (t.oid ? btn("ask", "Cek ulang", "Cek status pesanan") : btn("order", "Cek pesanan")) : "";
        if (!staff) return;
        const o = state.order;
        $("detail").innerHTML = `<h3>Detail percakapan</h3><b>${esc(t.label)}</b><p>${esc(t.topic)}</p>
 ${o?`<b>${esc(o.product)}</b><p>Rp${Number(o.amount).toLocaleString("id-ID")}<br>Bayar · ${esc(o.payment_status)}<br>Produk · ${esc(o.topup_status)}</p>${scope==="live"&&hasPermission("orders:view")?btn("transaction","Buka transaksi",t.oid):""}`:"<p>Tanpa pesanan terverifikasi</p>"}
 <small>Riwayat bantuan</small>${state.threads.filter(x=>x.id!==id&&x.contact===t.contact&&x.contact).map(x=>btn("select",x.topic+" · "+clock(x.updated),x.id)).join("")}
 ${closed?(t.stage==="done"?btn("archive","Arsipkan"):""):`${btn("priority",t.priority?"Hapus prioritas":"Prioritaskan")}
 <label>Alihkan ke<select id="lc-transfer"><option value="">Pilih admin</option>${state.agents.filter(x=>x!==t.agent).map(x=>`<option>${esc(x)}</option>`).join("")}</select></label>${btn("transfer","Alihkan")}`}
 ${btn("detail","Tutup detail")}`;
        if (transfer && $("transfer")) $("transfer").value = transfer;
        if ($("tools").dataset.mode !== id + mine + closed) {
            if ($("note")?.checked) $("input").value = "";
            $("tools").dataset.mode = id + mine + closed;
            $("tools").innerHTML = `<div class="lc-row">${mine?`<select aria-label="Balasan cepat" id="lc-quick"><option value="">Balasan cepat</option>${c.quick.map(x=>`<option>${esc(x)}</option>`).join("")}</select>`:""}<label><input type="checkbox" id="lc-note" ${mine?"":"checked disabled"}> Internal</label></div>`;
        }
        noteMode();
    }

    function noteMode() {
        const note = $("note")?.checked;
        $("input").placeholder = note ? "Catatan khusus admin…" : "Tulis pesan…";
        $("compose").classList.toggle("lc-private", !!note);
        root.querySelector('[data-act=attach]').hidden = !!note;
        $("compose").querySelector('[type=submit]').textContent = note ? "Catat" : "Kirim";
    }

    function notify(n) {
        document.querySelectorAll("[data-care-count]").forEach(b => b.textContent = n || "");
        if (sound && lastCount != null && n > lastCount) {
            const tone = sound.createOscillator(),
                gain = sound.createGain();
            tone.frequency.value = 720;
            gain.gain.value = .04;
            tone.connect(gain).connect(sound.destination);
            tone.start();
            tone.stop(sound.currentTime + .12);
        }
        lastCount = n;
    }
    async function refresh() {
        if (editing || orderId === "picker" || (!staff && !visible() && !customerToken && !shopStorage.getItem("care-v1")) || document.hidden || staff && !hasPermission("care:manage")) return;
        const run = ++serial,
            active = visible();
        try {
            const data = await request(active && id ? "?id=" + encodeURIComponent(id) + "&seen=" + seen : "");
            if (run !== serial) return;
            try {
                subscribe(data.channel);
            } catch {
                watch = "";
            }
            notify(data.threads.filter(t => t.unread || staff && t.stage === "queue").length);
            if (!active || !visible()) return;
            if (state && JSON.stringify(state) === JSON.stringify(data)) return;
            state = data;
            render();
            if (data.current && seen !== data.current.rev) {
                seen = data.current.rev;
                setTimeout(() => {
                    if (run === serial) refresh();
                }, 450);
            }
        } catch (e) {
            if (run === serial && active) err(e);
        }
    }
    async function select(next, oid = "") {
        if (busy) return;
        flow++;
        state = null;
        id = next;
        seen = 0;
        orderId = "";
        editing = false;
        root.classList.remove("lc-show-detail");
        $("list").textContent = "";
        if (staff) {
            $("detail").textContent = "";
            root.querySelector('[data-act=settings]').hidden = true;
        }
        $("layout").hidden = false;
        $("extra").hidden = true;
        $("compose").reset();
        $("tools").dataset.mode = "";
        $("hint").textContent = "Jangan kirim PIN, OTP, kata sandi atau data kartu.";
        $("log").dataset.content = "";
        $("log").dataset.thread = "";
        $("log").textContent = "Memuat…";
        $("context").innerHTML = "";
        $("actions").innerHTML = "";
        $("compose").hidden = true;
        err("");
        const run = flow;
        await refresh();
        if (run === flow && oid && state && !staff) await startOrder(oid);
    }
    async function act(action, body = "", extra = {}) {
        if (busy || !state) return;
        const run = flow;
        busy = true;
        serial++;
        err("");
        try {
            const result = await request("", {
                id,
                action,
                body,
                rev: state.current?.rev || 0,
                ...extra
            }, "POST");
            if (run !== flow) return;
            id = result.id;
            state = null;
            orderId = "";
            $("compose").reset();
            $("tools").dataset.mode = "";
            $("hint").textContent = "Jangan kirim PIN, OTP, kata sandi atau data kartu.";
            await refresh();
            $("log").scrollTop = $("log").scrollHeight;
        } catch (e) {
            if (run !== flow) return;
            if (orderId && !staff) {
                await pick().catch(() => {});
                err(e);
                return;
            }
            err(e);
            await refresh();
        } finally {
            busy = false;
        }
    }
    async function startOrder(oid) {
        if (!oid.trim()) return err("Pilih atau isi ID pesanan.");
        id = "";
        orderId = oid.trim();
        seen = 0;
        await act("send", "Cek status pesanan", {
            oid: orderId
        });
    }
    async function pick() {
        const run = ++flow;
        serial++;
        id = "";
        orderId = "picker";
        seen = 0;
        root.classList.add("lc-open");
        $("status").textContent = "Cek status pesanan";
        $("inbox").hidden = true;
        $("compose").hidden = true;
        $("context").innerHTML = "";
        $("actions").innerHTML = "";
        $("log").innerHTML = '<h3>Pilih pesanan</h3><p>Gunakan akun atau browser yang dipakai saat checkout.</p><div id="lc-orders"></div><input id="lc-oid" placeholder="ID pesanan" aria-label="ID pesanan">' + btn("verify", "Periksa pesanan", "", "lc-gold");
        const options = customerToken && !trialStore ? (await customerFetch("/api/customer/orders")).orders : [...new Set([shopStorage.getItem("last_order_id"), ...Object.keys(storedOrderAccessTokens())])].filter(Boolean).map(id => ({
            id
        }));
        if (flow === run) $("orders").innerHTML = options.map(o => btn("verify", (o.product_name || "Pesanan") + " · " + o.id, o.id, "lc-thread")).join("");
    }
    const ruleHTML = r => `<fieldset><label>Nama menu<input name="title" required maxlength="60" value="${esc(r.title)}"></label><label>Kata kunci, pisahkan dengan koma<input name="keys" maxlength="180" value="${esc(r.keys)}"></label><label>Jawaban<textarea name="reply" required maxlength="800">${esc(r.reply)}</textarea></label><label>Setelah menjawab<select name="action">${choices({reply:"Tunggu pertanyaan",queue:"Hubungkan ke admin",order:"Pilih pesanan",promo:"Lihat promo"},r.action)}</select></label>${btn("remove","Hapus aturan")}</fieldset>`;

    function extra(settings) {
        editing = true;
        serial++;
        $("extra").hidden = false;
        $("layout").hidden = true;
        const c = state.config,
            s = state.stats;
        $("extra").innerHTML = btn("back", "‹ Kembali") + (settings ? `
 <form id="lc-settings"><h2>Pengaturan · ${scope==="trial"?"Mode uji":"Toko asli"}</h2>
 <label>Nama asisten<input name="name" required maxlength="40" value="${esc(c.name)}"></label>
 <label>Sambutan<textarea name="welcome" required maxlength="300">${esc(c.welcome)}</textarea></label>
 <p>Jam admin WIB · Isi jam yang sama untuk 24 jam.</p>
 <div class="lc-row">${["start","end"].map((key,i)=>`<label>${i?"Tutup":"Buka"}<input name="${key}" type="number" min="0" max="23" required value="${c[key]}"></label>`).join("")}</div>
 <label>Pesan di luar jam kerja<textarea name="away" required maxlength="300">${esc(c.away)}</textarea></label>
 <label>Balasan cepat · satu per baris<textarea rows="5" name="quick">${esc(c.quick.join("\n"))}</textarea></label>
 <h3>Menu bantuan dan aturan bot</h3><p>Aturan pertama yang cocok akan dipakai. Pertanyaan lain masuk antrean admin.</p>
 <div id="lc-rules">${c.rules.map(ruleHTML).join("")}</div>
 ${btn("add","＋ Tambah aturan")} <button class="lc-gold">Simpan pengaturan</button></form>` : `
 <h2>Statistik pelayanan</h2><div class="lc-metrics">${[["Percakapan",s.total],["Belum selesai",s.total-s.solved],["Selesai",s.solved||0],["Selesai tanpa balasan admin",s.automated||0],["Respons pertama",s.seconds==null?"—":Math.round(s.seconds)+" detik"],["Kepuasan",s.stars?Number(s.stars).toFixed(1)+"/5 · "+s.votes+" suara":"—"]].map(([k,v])=>`<div>${k}<h3>${v}</h3></div>`).join("")}</div>
 <h3>Penanggung jawab terakhir</h3>${state.performance.map(a=>`<p>${esc(a.agent)} · ${a.total} chat · ${a.stars?Number(a.stars).toFixed(1)+"/5":"Belum dinilai"}</p>`).join("")||"Belum ada data."}`);
        const run = flow;
        if (settings) $("settings").onsubmit = async e => {
            e.preventDefault();
            const form = e.target,
                d = Object.fromEntries(new FormData(form));
            const rules = [...form.querySelectorAll("fieldset")].map(f => Object.fromEntries([...f.querySelectorAll("[name]")].map(n => [n.name, n.value.trim()])));
            try {
                await request("/" + scope + "/config", {
                    name: d.name,
                    welcome: d.welcome,
                    away: d.away,
                    start: +d.start,
                    end: +d.end,
                    quick: d.quick.split("\n").filter(s => s.trim()),
                    rules
                }, "PUT");
                if (run === flow) select("");
            } catch (e) {
                if (run === flow) err(e);
            }
        };
    }
    $("file").onchange = () => {
        $("hint").textContent = $("file").files[0]?.name || "Gambar belum dipilih.";
    };
    $("compose").onsubmit = async e => {
        e.preventDefault();
        const body = $("input").value.trim(),
            file = $("file").files[0];
        if (staff && $("note")?.checked) return act("note", body);
        if (!file) return act("send", body);
        if (file.size > 1048576) return err("Pilih JPG, PNG atau WebP maksimal 1 MB.");
        const reader = new FileReader(),
            run = flow;
        reader.onload = () => {
            if (run === flow) act("send", body, {
                image: reader.result.split(",")[1]
            });
        };
        reader.readAsDataURL(file);
    };
    root.addEventListener("change", e => {
        if (e.target === $("scope")) {
            if (busy) {
                e.target.value = scope;
                return;
            }
            scope = e.target.value;
            lastCount = null;
            ws?.close();
            $("filter").value = "all";
            $("find").value = "";
            select("");
        }
        if (state && e.target === $("filter")) renderList();
        if (e.target === $("note")) noteMode();
        if (e.target === $("quick")) $("input").value = e.target.value;
    });
    if (staff) $("find").oninput = () => {
        if (state) renderList();
    };
    root.addEventListener("click", async e => {
        const button = e.target.closest("[data-act]");
        if (!button) return;
        const {
            act: a,
            val: v
        } = button.dataset;
        if (a === "exit") return root.close();
        if (busy) return;
        err("");
        try {
            switch (a) {
                case "back":
                    return select("");
                case "select":
                    return select(v);
                case "order":
                    return await pick();
                case "ask":
                    return act("send", v);
                case "verify":
                    return startOrder(v || $("oid").value);
                case "attach":
                    return $("file").click();
                case "picture": {
                    const blob = await request("/image/" + encodeURIComponent(id) + "/" + v, null, "GET", true);
                    const url = URL.createObjectURL(blob),
                        preview = document.createElement("dialog");
                    preview.className = "lc-photo";
                    preview.innerHTML = '<button type="button">Tutup ×</button><img alt="Lampiran percakapan">';
                    preview.querySelector("img").src = url;
                    preview.querySelector("button").onclick = () => preview.close();
                    preview.onclose = () => {
                        URL.revokeObjectURL(url);
                        preview.remove();
                    };
                    document.body.append(preview);
                    preview.showModal();
                    break;
                }
                case "transfer":
                    return act("transfer", $("transfer").value);
                case "rate":
                    return act("rate", "", {
                        rating: +v
                    });
                case "transaction":
                    return window.showOrderDetail(v);
                case "detail":
                    return root.classList.toggle("lc-show-detail");
                case "settings":
                case "stats":
                    if (state) extra(a === "settings");
                    break;
                case "add":
                    return $("rules").insertAdjacentHTML("beforeend", ruleHTML({}));
                case "remove":
                    return button.closest("fieldset").remove();
                case "sound":
                    if (sound) {
                        sound.close();
                        sound = null;
                    } else {
                        sound = new AudioContext();
                        await sound.resume();
                    }
                    button.textContent = sound ? "Suara aktif" : "Suara mati";
                    break;
                default:
                    return act(a);
            }
        } catch (e) {
            err(e);
        }
    });
    if (!staff) root.addEventListener("close", () => {
        orderId = "";
    });
    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) refresh();
    });
    setInterval(() => {
        if (!busy && (!ws || ws.readyState !== 1 || visible())) refresh();
    }, 6500);
    if (staff || customerToken || shopStorage.getItem("care-v1")) setTimeout(() => {
        if (!visible() && !busy) refresh();
    }, 1800);
})();
