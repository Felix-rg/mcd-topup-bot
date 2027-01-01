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
    const shapes = {
        back:"M15 5l-7 7 7 7", exit:"M6 6l12 12M6 18L18 6", next:"M9 6l6 6-6 6",
        order:"M5 3h14v18l-4-2-3 2-3-2-4 2zM9 8h6M9 12h4",
        support:"M3 14v-3a9 9 0 0 1 18 0v5a4 4 0 0 1-4 4h-4M3 11h4v6H5a2 2 0 0 1-2-2zM21 11h-4v6h4",
        history:"M3 6v5h5M3 11a9 9 0 1 1 2 7M12 7v5l3 2",
        help:"M9 9a3 3 0 1 1 4 3c-1 .5-1 1-1 2M12 17h.01M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0",
        wallet:"M3 6h17v14H3zM3 6l13-3v3M20 11h-6v4h6", promo:"M3 3h9l9 9-9 9-9-9zM8 8h.01",
        attach:"M8 13l7-7a3 3 0 0 1 4 4l-9 9a5 5 0 0 1-7-7l9-9M7 15l9-9",
        send:"M3 3l18 9-18 9 3-9zM6 12h15", menu:"M3 6h18M3 12h18M3 18h18",
        down:"M6 9l6 6 6-6", detail:"M12 11v5M12 7h.01M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0",
        bolt:"M13 2L4 14h7l-1 8 10-13h-8z"
    };
    const icon = key => `<svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${shapes[key]}"/></svg>`;
    const tool = (key, label) => `<button type="button" class="lc-icon" data-act="${key}" title="${label}" aria-label="${label}">${icon(key)}</button>`;
    let historyOpen=false, previousId="";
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
                fitPanel();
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
            resetComposer();
            $("list").textContent = "";
            $("log").textContent = "";
        });
        if (location.hash === "#bantuan") setTimeout(() => document.querySelector(".lc-launch").click(), 100);
    } else {
        window.loadCare = (context = {}) => {
            if (!ensurePermission("care:manage")) return;
            hideWorkspace();
            setActiveMenu("nav-care");
            byId("page-title").innerText = "LIXAFA Care";
            root.style.display = "flex";
            fitPanel();
            if (context.live && !busy) {
                if (scope !== "live") {
                    scope = $("scope").value = "live";
                    lastCount = null;
                    ws?.close();
                }
                $("filter").value = context.order ? "all" : "queue";
                $("find").value = context.order || "";
            }
            select("");
        };
    }
    root.classList.add("lc");
    root.innerHTML = `
<div class="lc-head">
 ${staff?`<button class="lc-icon lc-menu" type="button" aria-label="Menu admin" data-bs-toggle="offcanvas" data-bs-target="#mobileSidebar">${icon("menu")}</button>`:tool("back","Kembali")}
 <img src="/web/lixafa.webp" width="32" height="32" alt="">
 <div class="lc-title"><strong id="lc-name">LIXAFA Care</strong><small id="lc-status">Menghubungkan…</small></div>
 ${staff?`<select aria-label="Antrean" id="lc-scope"><option value="live">Toko asli</option><option value="trial">Mode uji</option></select><div class="lc-options">${btn("sound","Suara mati")}${btn("stats","Statistik")}${btn("settings","Atur bot")}</div>`:tool("history","Riwayat chat")+tool("exit","Tutup")}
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
  <div class="lc-scroll"><div id="lc-log" role="log" aria-label="Percakapan"></div>
    <button type="button" id="lc-jump" data-act="jump" hidden>Pesan terbaru ${icon("down")}</button>
  </div>
  <div id="lc-actions"></div>
  <form id="lc-compose">
    <div id="lc-tools"></div>
    <div id="lc-preview" hidden><img alt="Lampiran"><span role="status"></span>${tool("exit","Hapus lampiran").replace('data-act="exit"','data-act="clear"')}</div>
    <div class="lc-send">
     <input type="file" accept="image/jpeg,image/png,image/webp,image/heic,image/heif" id="lc-file" hidden>
     ${tool("attach","Lampirkan gambar")}
     <textarea id="lc-input" rows="1" maxlength="1500" aria-label="Pesan" placeholder="Tulis pesan…"></textarea>
     <button class="lc-gold" type="submit" aria-label="Kirim" title="Kirim">${icon("send")}</button>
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
        const headers = staff ? {} : {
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
        const row = (act, label, glyph, value="") => `<button type="button" data-act="${act}" data-val="${esc(value)}">${icon(glyph)}<span>${esc(label)}</span>${icon("next")}</button>`;
        return `<div class="lc-intro"><h2>${esc(c.welcome)}</h2>
 <p>${state.outside?"Admin sedang di luar jam layanan. Kamu tetap bisa kirim pesan.":"Pilih topik atau langsung tulis pertanyaanmu."}</p></div>
 <div class="lc-shortcuts">
 <button type="button" data-act="order">${icon("order")}Cek pesanan</button>
 <button type="button" data-act="ask" data-val="Hubungi admin">${icon("support")}Hubungi admin</button></div>
 ${c.rules.length?'<h3>Topik bantuan</h3>':""}
 <div class="lc-topics">${c.rules.map(x=>row("ask",x,/bayar/i.test(x)?"wallet":/promo/i.test(x)?"promo":/top up/i.test(x)?"bolt":/masuk/i.test(x)?"order":"help",x)).join("")}</div>
 ${state.threads.length?`<div class="lc-topics lc-recent">${row("history","Riwayat chat ("+state.threads.length+")","history")}</div>`:""}`;
    }

    function render() {
        const c = state.config,
            t = state.current;
        const transfer = $("transfer")?.value;
        $("name").textContent = staff ? "Kotak masuk" : c.name;
        $("status").textContent = (scope === "trial" ? "Mode uji · " : "") + (t ? states[t.stage] + (t.agent ? " · " + t.agent : "") : staff ? state.threads.filter(i => i.stage === "queue").length + " menunggu admin" : "Asisten otomatis");
        root.classList.toggle("lc-open", !!t || historyOpen);
        root.classList.toggle("lc-history", historyOpen);
        if (historyOpen) $("status").textContent = scope==="trial"?"Mode uji · Riwayat":"Riwayat chat";
        if(!staff) root.querySelector(".lc-head [data-act=history]").classList.toggle("lc-unread",state.threads.some(x=>x.unread));
        $("inbox").hidden = !staff && !historyOpen;
        $("compose").hidden = historyOpen || staff && !t || !!t && ["done", "archive"].includes(t.stage);
        renderList();
        if (staff) {
            root.querySelector('[data-act=settings]').hidden = !state.owner;
            $("detail").innerHTML = "";
        }
        if (!t) {
            $("context").innerHTML = "";
            $("actions").innerHTML = "";
            $("tools").innerHTML = "";
            if(historyOpen)return;
            if (!orderId) $("log").innerHTML = staff ? '<div class="lc-intro"><h2>Pilih percakapan</h2><p>Gunakan filter Menunggu admin untuk mulai melayani.</p></div>' : home();
            return;
        }
        const closed = ["done", "archive"].includes(t.stage),
            mine = state.me === t.agent;
        const controls = staff ? `${tool("back","Antrean")}${!closed&&!mine?btn("claim","Ambil alih","","lc-gold"):""}${tool("detail","Detail")}` : "";
        $("context").innerHTML = `<div class="lc-row">${controls}<strong>${esc(staff?t.label:t.topic)}</strong>${closed?btn("reopen","Buka lagi"):btn("close","Selesai")}</div>` +
            (t.oid ? `<small>${esc(t.oid)}${!staff&&state.order?" · "+esc(state.order.product)+" · Rp"+Number(state.order.amount).toLocaleString("id-ID"):""}</small>` : "");
        const log = $("log"),
            stick = log.scrollHeight - log.clientHeight - log.scrollTop < 70;
        const first = log.dataset.thread !== id;
        const last = first ? 0 : Number(log.lastElementChild?.dataset.seq || 0);
        const messages = state.messages.map(m => {
            const own = staff ? m.kind === "staff" : m.kind === "user";
            const read = (staff ? t.user_seen : t.staff_seen) >= m.seq;
            return `<div data-seq="${m.seq}" class="lc-msg ${!first&&m.seq>last?"lc-fresh":""} ${own?"lc-own":""} lc-${esc(m.kind)}">
    <small>${esc(m.kind==="note"?"Catatan internal · "+m.author:own?"Kamu":m.author)}</small>
    <div>${esc(m.body)}</div>${m.attached?btn("picture","Lihat gambar",m.seq):""}
    ${!staff&&!closed&&!t.oid&&m.kind==="order"&&t.stage==="bot"&&m===state.messages.at(-1)?btn("order","Pilih pesanan"):""}
    ${!staff&&m.kind==="promo"&&scope==="live"?'<a href="/promo/latest">Lihat promo →</a>':""}
    <small>${clock(m.sent)}${own?(read?" · Dibaca":" · Terkirim"):""}</small></div>`;
        }).join("");
        const markup = messages.replaceAll("lc-fresh ", "");
        if (log.dataset.content !== markup) {
            log.innerHTML = messages;
            log.dataset.content = markup;
            log.dataset.thread = id;
            if (first || stick) requestAnimationFrame(()=>{if(state?.current?.id===t.id)toBottom();});
            else if(state.messages.at(-1)?.seq>last) $("jump").hidden=false;
        }
        $("actions").innerHTML = closed ? (t.rating ? "Penilaian " + t.rating + "/5" : staff ? "" : 'Nilai layanan ' + [1, 2, 3, 4, 5].map(n => btn("rate", n + "★", n)).join("")) :
            !staff && t.stage === "bot" ? btn("ask", "Hubungi admin", "Hubungi admin") + (t.oid ? btn("ask", "Cek ulang", "Cek status pesanan") : btn("order", "Cek pesanan")) : "";
        if (!staff) {
            if (!closed && t.stage==="bot") {
                const kind=state.messages.at(-1)?.kind;
                const hints={
                    debit:["Sudah","Belum"],
                    method:["QRIS","Transfer bank"],
                    clarify:["Kendala pembayaran","Produk belum masuk","Promo dan voucher"],
                    guide:["Cara top up","Cara bayar","Cek pesanan","Promo dan voucher"]
                }[kind];
                if(kind==="order"||hints){
                    $("actions").innerHTML=(hints||[]).map(v=>btn("ask",v,v)).join("")+btn("ask","Hubungi admin","Hubungi admin");
                }
            } else if (t.stage==="queue" && !t.agent) {
                $("actions").innerHTML=btn("resume_bot","Kembali ke bot");
            }
            return;
        }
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
        const submit=$("compose").querySelector('[type=submit]');
        submit.innerHTML = note ? "Catat" : icon("send");
        submit.title = note ? "Catat" : "Kirim";
        submit.setAttribute("aria-label", submit.title);
        if(note) clearFile();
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
    async function select(next, oid = "", history = false) {
        if (busy) return;
        flow++;
        historyOpen=history;
        previousId="";
        $("jump").hidden=true;
        $("inbox").scrollTop=0;
        root.classList.remove("lc-editing");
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
        resetComposer();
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
        root.classList.add("lc-busy");
        $("input").readOnly=true;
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
            resetComposer();
            $("tools").dataset.mode = "";
            $("hint").textContent = "Jangan kirim PIN, OTP, kata sandi atau data kartu.";
            await refresh();
            toBottom();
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
            root.classList.remove("lc-busy");
            $("input").readOnly=false;
        }
    }
    async function startOrder(oid) {
        if (!oid.trim()) return err("Pilih atau isi ID pesanan.");
        id = previousId;
        orderId = oid.trim();
        seen = 0;
        await act("send", "Cek status pesanan", {
            oid: orderId
        });
    }
    async function pick() {
        const run = ++flow;
        serial++;
        if(orderId!=="picker" && !orderId) previousId=state.current?.oid?"":id;
        id = "";
        orderId = "picker";
        $("jump").hidden=true;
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
    const ruleHTML = r => `<fieldset><label>Nama menu<input name="title" required maxlength="60" value="${esc(r.title)}"></label><label>Kata kunci, pisahkan dengan koma<input name="keys" maxlength="180" value="${esc(r.keys)}"></label><label>Jawaban<textarea name="reply" required maxlength="800">${esc(r.reply)}</textarea></label><label>Setelah menjawab<select name="action">${choices({reply:"Tunggu pertanyaan",queue:"Tawarkan bantuan admin",order:"Pilih pesanan",promo:"Lihat promo"},r.action)}</select></label>${btn("remove","Hapus aturan")}</fieldset>`;

    function extra(settings) {
        editing = true;
        root.classList.add("lc-editing");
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
 <h3>Menu bantuan dan aturan bot</h3><p>Aturan pertama yang cocok akan dipakai. Bot menunggu permintaan pelanggan sebelum meneruskan chat. Untuk aturan bantuan admin, tulis jawaban sebagai tawaran.</p>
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
    const log=$("log"), field=$("input"), fileInput=$("file");
    let attachment=null, frame=0, followLatest=true;
    function nearEnd(){
        return log.scrollHeight-log.clientHeight-log.scrollTop < 60;
    }
    function toBottom(){
        scrollGesture=0;
        followLatest=true;
        log.scrollTop=log.scrollHeight;
        $("jump").hidden=true;
    }
    function fitPanel(){
        if(!visible())return;
        const viewport=window.visualViewport;
        const stick=id && followLatest;
        root.style.setProperty("--lc-height",Math.floor(viewport?.height || innerHeight)+"px");
        root.style.setProperty("--lc-top",Math.round(viewport?.offsetTop || 0)+"px");
        root.classList.toggle("lc-short",(viewport?.height || innerHeight)<500);
        if(stick)toBottom();
    }
    function updateViewport(){
        cancelAnimationFrame(frame);
        frame=requestAnimationFrame(fitPanel);
    }
    window.visualViewport?.addEventListener("resize",updateViewport);
    window.visualViewport?.addEventListener("scroll",updateViewport);
    window.addEventListener("resize",updateViewport);
    let scrollGesture=0;
    for(const type of ["wheel","touchmove","pointerdown","keydown"]){
        log.addEventListener(type,()=>{scrollGesture=performance.now()+1000;},{passive:true});
    }
    log.addEventListener("scroll",()=>{
        if(nearEnd() || performance.now()<scrollGesture)followLatest=nearEnd();
        if(followLatest)$("jump").hidden=true;
    });
    if(window.ResizeObserver) new ResizeObserver(()=>{
        if(id && followLatest && visible())toBottom();
    }).observe(log);
    function expand(){
        const stick=id && nearEnd();
        field.style.height="auto";
        field.style.height=(field.scrollHeight+2)+"px";
        if(stick)toBottom();
    }
    field.addEventListener("input",expand);
    field.addEventListener("keydown",e=>{
        if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing && matchMedia("(pointer:fine)").matches){
            e.preventDefault();
            if(!busy)$("compose").requestSubmit();
        }
    });
    const submitButton=$("compose").querySelector('[type=submit]');
    function clearFile(){
        if(attachment?.url)URL.revokeObjectURL(attachment.url);
        attachment=null;
        submitButton.disabled=false;
        fileInput.value="";
        $("preview").hidden=true;
        $("preview").querySelector("img").removeAttribute("src");
        $("preview").querySelector("span").textContent="";
    }
    function resetComposer(){
        $("compose").reset();
        field.style.height="";
        clearFile();
    }
    // Leave room for base64, JSON and the caption in a 1 MiB request.
    async function compressPhoto(file, job) {
        const url=URL.createObjectURL(file);
        const photo=new Image();
        const canvas=document.createElement("canvas");
        try {
            photo.src=url;
            await photo.decode();
            const ctx=canvas.getContext("2d", {alpha:false});
            // Match the server's pixel budget without shrinking long receipts to a narrow strip.
            const aspect=Math.max(photo.naturalWidth,photo.naturalHeight)/Math.min(photo.naturalWidth,photo.naturalHeight);
            const limit=aspect>=2 ? Math.min(4096,Math.floor(1440*Math.sqrt(aspect))) : 1440;
            for(const edge of [limit, limit*0.78, limit*0.62]){
                if(attachment!==job) return;
                const ratio=Math.min(1, edge/Math.max(photo.naturalWidth,photo.naturalHeight));
                canvas.width=Math.max(1, Math.round(photo.naturalWidth*ratio));
                canvas.height=Math.max(1, Math.round(photo.naturalHeight*ratio));
                ctx.fillStyle="#fff";
                ctx.fillRect(0,0,canvas.width,canvas.height);
                ctx.drawImage(photo,0,0,canvas.width,canvas.height);
                for(const quality of [0.86,0.72,0.58]){
                    if(attachment!==job) return;
                    const blob=await new Promise(resolve=>canvas.toBlob(resolve,"image/jpeg",quality));
                    if(blob && blob.size<=600000) return blob;
                }
            }
            throw Error();
        } finally {
            URL.revokeObjectURL(url);
            canvas.width=canvas.height=0;
        }
    }
    fileInput.onchange=async()=>{
        const file=fileInput.files[0];
        clearFile();
        err("");
        if(!file)return;
        if(!["image/png","image/webp","image/jpeg","image/heic","image/heif"].includes(file.type)){
            return err("Pilih foto JPG, PNG atau WebP.");
        }
        const job=attachment={};
        const preview=$("preview"), img=preview.querySelector("img"), label=preview.querySelector("span");
        submitButton.disabled=true;
        img.hidden=true;
        label.textContent="Mengompres foto…";
        preview.hidden=false;
        try {
            const blob=await compressPhoto(file,job);
            if(attachment!==job)return;
            const data=await new Promise((resolve,reject)=>{
                const reader=new FileReader();
                reader.onload=()=>resolve(reader.result);
                reader.onerror=reject;
                reader.readAsDataURL(blob);
            });
            if(attachment!==job)return;
            job.image=data.split(",")[1];
            img.src=URL.createObjectURL(blob);
            job.url=img.src;
            img.hidden=false;
            const kb=n=>Math.ceil(n/1024)+" KB";
            label.textContent="Foto siap · "+(blob.size<file.size ? kb(file.size)+" → " : "")+kb(blob.size);
            submitButton.disabled=false;
        } catch {
            if(attachment!==job)return;
            clearFile();
            err("Foto belum bisa diproses di browser ini. Coba JPG, PNG atau WebP.");
        }
    };
    $("compose").onsubmit = e => {
        e.preventDefault();
        const body=$("input").value.trim();
        if (staff && $("note")?.checked) return act("note", body);
        if (attachment && !attachment.image) return;
        return act("send", body, attachment ? {image:attachment.image} : {});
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
        if (e.target === $("quick")) {
            $("input").value=e.target.value;
            expand();
            $("input").focus();
        }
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
                    return select(orderId==="picker"?previousId:"");
                case "jump":return toBottom();
                case "history":return select("","",true);
                case "clear":return clearFile();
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
        clearFile();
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
