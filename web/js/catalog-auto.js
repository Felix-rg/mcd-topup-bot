// Provider data is untrusted. Escape strings, bind actions by index and send only decision keys.
window.loadAutoCatalog = async function (root, owner) {
    const endpoint = "/admin/api/catalog/auto";
    const labels = {selected:"Terpilih", reserve:"Cadangan", review:"Perlu dicek", excluded:"Disisihkan", blocked:"Diblokir"};
    const esc = escapeHtml;
    const rupiah = value => value == null ? "–" : "Rp" + Number(value).toLocaleString("id-ID");
    const date = value => value ? new Date(value).toLocaleString("id-ID", {
        timeZone:"Asia/Jakarta", day:"numeric", month:"short", hour:"2-digit", minute:"2-digit",
    }) + " WIB" : "Belum ada";
    let data, q = "", status = "", page = 1, busy = false;

    const field = (name, label, value, min, max, step=1) =>
        `<label>${label}<input type="number" name="${name}" required min="${min}" max="${max}" step="${step}" value="${value}"></label>`;

    function rulePanel(category) {
        const rule = data.policy.rules.find(r => r.category === category);
        return `<fieldset><legend><label><input name="${category}" type="checkbox" ${rule ? "checked" : ""}> ${category}</label></legend>
            <div class="ca-tags">${data.brands[category].map(brand => `<label>
                <input type="checkbox" name="${category}-brands" value="${esc(brand)}"
                    ${!rule?.brands.length || rule.brands.includes(brand) ? "checked" : ""}> ${esc(brand)}</label>`).join("")}</div>
            <div class="ca-fields">
                ${field(category+"-percent", "Margin (%)", rule?.percent ?? 5, 0, 500, "any")}
                ${field(category+"-minimum", "Laba min. (Rp)", rule?.minimum ?? 1500, 1, 10000000)}
                ${field(category+"-round_to", "Pembulatan (Rp)", rule?.round_to ?? 100, 1, 100000)}
            </div></fieldset>`;
    }

    function settings() {
        const p = data.policy;
        return `<details class="ca-config"><summary>Atur kategori, harga dan pemasok</summary>
            <form id="ca-rules">
                <p>Harga jual memakai margin atau laba minimum, mana yang lebih besar. Hasilnya dibulatkan ke atas.</p>
                <div class="ca-groups">${["Games","Pulsa"].map(rulePanel).join("")}</div>
                <div class="ca-fields">
                    ${field("interval_minutes","Interval (menit)",p.interval_minutes,5,720)}
                    ${field("max_increase","Batas kenaikan (%)",p.max_increase,0,500)}
                    ${field("min_success","Sukses min. (%)",p.min_success,0,100)}
                    ${field("min_samples","Min. transaksi",p.min_samples,1,1000)}
                </div>
                <p>Pisahkan nama dengan koma. Pemasok prioritas didahulukan sesuai urutan, meski lebih mahal. Kosongkan untuk memilih harga termurah.</p>
                <div class="ca-fields">
                    <label>Prioritas<input name="preferred" value="${esc(p.preferred.join(", "))}"></label>
                    <label>Blokir<input name="blocked" value="${esc(p.blocked.join(", "))}"></label>
                </div>
                <button class="ca-primary">Simpan dan hitung ulang</button>
            </form></details>`;
    }

    function offer(item, index) {
        const raw = item.raw;
        const btn = (action, title) => `<button type="button" data-action="${action}" data-row="${index}">${title}</button>`;
        const controls = owner ? [
            item.separate ? btn("separate","Jual terpisah") : "",
            item.previous ? btn("approve_price","Setujui kenaikan") : "",
            item.decision ? btn("reset","Atur ulang") : "",
            item.status !== "blocked" ? btn("block","Blokir penawaran") : "",
        ].join("") : "";
        return `<article class="ca-offer">
            <div><strong>${esc(item.name || "Tanpa nama")}</strong>
                <small>${esc(item.brand)} · ${esc(raw.type || "Tanpa tipe")} · ${esc(item.sku || "Tanpa SKU")}</small>
                ${raw.desc && raw.desc !== item.name ? `<small>${esc(raw.desc)}</small>` : ""}
            </div>
            <div><strong>${esc(item.seller || "Tanpa pemasok")}</strong>
                <small>Stok ${raw.unlimited_stock ? "tidak terbatas" : esc(String(raw.stock ?? "?"))}</small>
                <small>${item.samples ? `${item.success}% sukses dari ${item.samples}${item.seconds != null ? " · "+item.seconds+" dtk" : ""}` : "Belum ada statistik"}</small>
            </div>
            <div>Modal ${rupiah(item.cost)}
                <small>Jual ${rupiah(item.price)}</small>
                ${item.previous ? `<small>Sebelumnya ${rupiah(item.previous)}</small>` : ""}
            </div>
            <div><span class="ca-status ca-${item.status}">${labels[item.status]}</span>
                <small>${item.status === "selected" ? item.alternatives+" cadangan" : esc(item.reason)}</small>
                <div class="ca-row">${controls}</div>
            </div>
        </article>`;
    }

    function render() {
        const s = data.summary;
        const pages = Math.max(1, Math.ceil(data.total / 40));
        const cooling = data.next_fetch && Date.parse(data.next_fetch) > Date.now();
        root.innerHTML = `<header class="ca-row">
            <div class="ca-grow"><div class="ca-kicker">DIGIFLAZZ &nbsp; / &nbsp; PRABAYAR</div>
            <h2>Katalog otomatis <span class="ca-status ${data.enabled ? "ca-selected" : ""}">${data.enabled ? "Aktif" : "Pratinjau"}</span></h2></div>
            <button data-action="reload">Muat ulang</button>
            ${owner ? `<button data-action="refresh" ${!data.available || data.busy || cooling ? "disabled" : ""}>${data.busy ? "Mengambil…" : "Ambil harga"}</button>
                <button class="ca-primary" data-action="${data.enabled ? "pause" : "activate"}"
                ${!data.enabled && (!data.available || !s.selected || data.busy) ? "disabled" : ""}>${data.enabled ? "Jeda produk otomatis" : "Terbitkan & aktifkan otomatis"}</button>` : ""}
        </header>
        <p>Terakhir diambil ${date(data.source_at)}${data.next_fetch ? " · "+(data.enabled ? "Jadwal berikutnya " : "Bisa diambil lagi ")+ date(data.next_fetch) : ""}</p>
        ${!data.available ? '<p class="ca-note">Akses harga belum aktif di server. Aktifkan DIGIFLAZZ_CATALOG_PRICE_LIST_ENABLED untuk membaca daftar akun buyer.</p>' : ""}
        ${data.error || s.expired ? `<p class="ca-note" role="alert">${esc(data.error)} ${s.expired ? "Harga kedaluwarsa. Penjualan produk otomatis ditahan." : ""}</p>` : ""}
        <div class="ca-summary">${[["Penawaran",s.total],["Terpilih",s.selected],["Terbit",data.published],["Perlu dicek",s.review]].map(([label,n]) =>
            `<div><span>${label}</span><strong>${(n || 0).toLocaleString("id-ID")}</strong></div>`).join("")}</div>
        <div class="ca-guide">
            <strong>${data.enabled ? "Sinkronisasi aktif" : data.busy ? "Mengambil penawaran…" : !data.source_at ? "1 · Ambil harga dari Digiflazz" : !s.selected ? "2 · Periksa aturan dan alasan penolakan" : "3 · Periksa harga jual sebelum terbit"}</strong>
            <p>${data.enabled ? "Saat harga diperbarui, pilihan yang lolos langsung masuk ke Produk. Cek status Tayang di sana. Produk manual tidak berubah."
                : "Ambil harga hanya membuat pratinjau. Periksa kategori, margin dan pemasok. Setelah owner menerbitkan, produk terpilih masuk ke Produk dan diperbarui berkala."}</p>
            ${hasPermission("products:manage") ? '<button type="button" data-action="products">Lihat produk Digiflazz di toko</button>' : ""}
        </div>
        ${data.enabled ? `<p>Perhitungan terakhir mengubah ${s.repriced || 0} harga, mengganti ${s.switched || 0} pemasok dan menyembunyikan ${s.hidden || 0} produk.</p>` :
            ""}
        ${owner ? settings() : ""}
        <form id="ca-filter" class="ca-row">
            <input aria-label="Cari penawaran" type="search" class="ca-grow" placeholder="Cari produk, SKU atau pemasok" name="q" maxlength="150" value="${esc(q)}">
            <select name="status" aria-label="Status penawaran"><option value="">Semua status</option>
                ${Object.entries(labels).map(([v,label]) => `<option value="${v}" ${status === v ? "selected" : ""}>${label} (${s[v] || 0})</option>`).join("")}
            </select><button>Cari</button>
        </form>
        <div>${data.items.map(offer).join("") || `<p class="ca-empty">${s.total ? "Tidak ada penawaran yang cocok." : "Belum ada daftar harga. Ambil harga untuk melihat hasil seleksi."}</p>`}</div>
        <footer class="ca-row"><span class="ca-grow">${data.total} penawaran · Halaman ${page} dari ${pages}</span>
            <button data-action="prev" ${page <= 1 ? "disabled" : ""}>Sebelumnya</button>
            <button data-action="next" ${page >= pages ? "disabled" : ""}>Berikutnya</button>
        </footer>`;
        if (cooling && owner && data.available && !data.busy) {
            const refresh = root.querySelector('[data-action="refresh"]');
            setTimeout(() => { if (refresh.isConnected) refresh.disabled = false; }, Date.parse(data.next_fetch)-Date.now()+1000);
        }
    }

    function readPolicy(form) {
        const f = new FormData(form);
        const rules = ["Games","Pulsa"].filter(c => f.has(c)).map(category => {
            const brands = f.getAll(category+"-brands");
            if (!brands.length) throw new Error("Pilih merek untuk kategori "+category+".");
            return {category, brands, percent:+f.get(category+"-percent"), minimum:+f.get(category+"-minimum"), round_to:+f.get(category+"-round_to")};
        });
        if (!rules.length) throw new Error("Pilih minimal satu kategori.");
        const names = key => f.get(key).split(",").map(v => v.trim()).filter(Boolean);
        return {rules, preferred:names("preferred"), blocked:names("blocked"),
            interval_minutes:+f.get("interval_minutes"), max_increase:+f.get("max_increase"),
            min_success:+f.get("min_success"), min_samples:+f.get("min_samples")};
    }

    async function load(action, body) {
        if (busy) return;
        busy = true;
        root.inert = true;
        root.setAttribute("aria-busy","true");
        try {
            if (action) await api(endpoint + "/" + action, {
                method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body || {}),
            });
            data = await api(endpoint + "?" + new URLSearchParams({q,status,page}));
            if (page > 1 && !data.items.length) {
                page = 1;
                data = await api(endpoint + "?" + new URLSearchParams({q,status,page}));
            }
            render();
        } catch (err) {
            if (!data) root.innerHTML = '<p>Gagal memuat katalog otomatis.</p><button data-action="reload">Coba lagi</button>';
            showError(err, "Katalog gagal diperbarui.");
        } finally {
            root.inert = false;
            root.removeAttribute("aria-busy");
            busy = false;
        }
    }

    root.onsubmit = e => {
        e.preventDefault();
        if (e.target.id === "ca-filter") {
            const fields = new FormData(e.target);
            q = fields.get("q").trim();
            status = fields.get("status");
            page = 1;
            void load();
        } else if (owner && e.target.id === "ca-rules") {
            try {
                const policy = readPolicy(e.target);
                if (!data.enabled || confirm("Terapkan aturan baru ke produk yang sedang dijual?"))
                    void load("change",{action:"policy",revision:data.revision,policy});
            } catch (err) { showError(err,"Periksa aturan harga."); }
        }
    };
    root.onclick = e => {
        const button = e.target.closest("[data-action]");
        if (!button || busy) return;
        const action = button.dataset.action;
        if (["prev","next","reload"].includes(action)) {
            page += action === "prev" ? -1 : action === "next" ? 1 : 0;
            void load();
            if (action !== "reload") root.querySelector("#ca-filter").scrollIntoView({block:"start"});
            return;
        }
        if (action === "products") return void window.loadProducts(true);
        if (!owner) return;
        if (action === "refresh") return void load("refresh");
        const item = data.items[button.dataset.row];
        const prompts = {
            activate:"Terbitkan "+data.summary.selected+" produk dan perbarui secara berkala?",
            pause:"Sembunyikan semua produk otomatis dan hentikan sinkronisasi? Pesanan yang belum terkirim akan menunggu.",
            separate:"Jual "+item?.name+" sebagai produk tersendiri dari "+item?.seller+"? Pastikan varian dan tujuan sudah sesuai.",
            block:"Keluarkan SKU "+item?.sku+" dari pilihan pemasok?",
            reset:"Hapus keputusan manual untuk SKU "+item?.sku+"?",
            approve_price:"Setujui kenaikan harga jual "+rupiah(item?.previous)+" menjadi "+rupiah(item?.price)+"?",
        };
        if (prompts[action] && confirm(prompts[action])) void load("change",{action,revision:data.revision,key:item?.key});
    };
    root.textContent = "Memuat katalog otomatis…";
    await load();
};
