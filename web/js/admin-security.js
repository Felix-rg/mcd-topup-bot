(() => {
    const el = id => document.getElementById("security-" + id);
    const panel = el("panel");
    const fmt = new Intl.DateTimeFormat("id-ID", {
        dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Jakarta"
    });
    let unread = [];
    let pending = 0;

    function render(row) {
        const card = document.createElement("div");
        card.className = "security-row text-break";
        const title = document.createElement("strong");
        title.textContent = row.username + " · " + row.device;
        const status = document.createElement("div");
        status.className = "small " + (row.active ? "security-state" : "security-muted");
        status.textContent = row.current ? "Perangkat ini" : row.active ? "Aktif" : "Sesi berakhir";
        if (row.new_device) status.textContent += " · Perangkat baru";
        const meta = document.createElement("div");
        meta.className = "small security-muted";
        meta.textContent = fmt.format(new Date(row.issued * 1000)) + " WIB · IP " + row.address;
        card.append(title, status, meta);
        if (row.active) {
            const button = document.createElement("button");
            button.className = "btn btn-outline-danger btn-sm mt-2";
            button.textContent = row.current ? "Keluar dari perangkat ini" : "Putuskan sesi";
            button.onclick = async () => {
                if (!window.confirm("Keluarkan " + row.username + " dari " + row.device + "?")) return;
                if (row.current) return window.logout();
                await update("/admin/api/sessions/" + encodeURIComponent(row.id), {method: "DELETE"});
            };
            card.append(button);
        }
        return card;
    }

    async function update(path, options) {
        const id = ++pending;
        try {
            if (path) await api(path, options);
            const data = await api("/admin/api/sessions");
            if (pending !== id) return;
            const rows = data.sessions;
            unread = rows.filter(row => row.unread && data.owner).map(row => row.id);
            el("count").textContent = unread.length ? "(" + unread.length + ")" : "";
            el("alert").hidden = el("seen").hidden = !unread.length;
            el("alert").textContent = unread.length + " login dari perangkat baru. Periksa sekarang →";
            if (!panel.open) return;
            el("status").textContent = (data.mfa ? "Verifikasi dua langkah aktif. " : "") +
                (data.owner ? "Riwayat login semua admin." : "Riwayat login akunmu.");
            el("list").replaceChildren(...rows.map(render));
        } catch {
            el("status").textContent = "Gagal memuat sesi. Tutup dan buka kembali menu Keamanan.";
            el("count").textContent = "!";
        }
    }
    el("alert").onclick = el("open").onclick = () => {
        el("status").textContent = "Memuat sesi…";
        el("list").replaceChildren();
        panel.showModal();
        update();
    };
    el("seen").onclick = () => update("/admin/api/sessions/seen", {
        method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(unread)
    });
    window.addEventListener("pageshow", event => {
        if (event.persisted) location.reload();
    });
    document.addEventListener("visibilitychange", () => { if (!document.hidden) update(); });
    setInterval(() => { if (!document.hidden && !panel.open) update(); }, 60000);
    update();
})();
