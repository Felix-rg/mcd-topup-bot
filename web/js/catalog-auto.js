// Provider data is untrusted. Escape strings, bind actions by index and send only decision keys.
window.loadAutoCatalog = async function (root, owner, filter = {}) {
    const endpoint = "/admin/api/catalog/auto";
    const labels = {pending:"Menunggu persetujuan", selected:"Terpilih", reserve:"Cadangan", review:"Perlu dicek", excluded:"Disisihkan", blocked:"Diblokir"};
    const esc = escapeHtml;
    const rupiah = value => value == null ? "–" : "Rp" + Number(value).toLocaleString("id-ID");
    const date = value => value ? new Date(value).toLocaleString("id-ID", {
        timeZone:"Asia/Jakarta", day:"numeric", month:"short", hour:"2-digit", minute:"2-digit",
    }) + " WIB" : "Belum ada";
    let data, q = String(filter.q || "").slice(0,150), status = filter.status==="pending"?"pending":"", page = 1, busy = false;

    const field = (name, label, value, min, max, step=1) =>
        `<label>${label}<input type="number" name="${name}" required min="${min}" max="${max}" step="${step}" value="${value}"></label>`;

    const key = v => v.trim().toLowerCase().replace(/\s+/g," ");
    const isGame = source => /^games?$/.test(key(source));
    function moved(v) {
        return isGame(v.source) && data.summary.game_sources?.some(g=>key(g.brand)===key(v.brand) && g.direct && !g.voucher);
    }
    function extraGames(rule) {
        const legacy = (data.policy.channels || []).filter(moved);
        const chosen = new Set([...(rule?.brands || []), ...legacy.map(v=>v.brand)].map(key));
        const names = new Map((rule?.brands || []).filter(b=>!data.brands.Games.includes(b)).map(b=>[key(b),b]));
        for (const g of data.summary.game_sources || []) if (g.direct && !names.has(key(g.brand))) names.set(key(g.brand),g.brand);
        if (!names.size) return "";
        return `<p><b>Provider dari Digiflazz</b></p>
            ${legacy.length?`<p class="ca-note">${esc(legacy.map(v=>v.brand).join(", "))} sebelumnya masuk voucher. Simpan untuk memindahkannya ke Games.</p>`:""}
            <input type="search" data-find-game placeholder="Cari provider game" aria-label="Cari provider game">
            <div class="ca-tags ca-games">${[...names].sort((a,b)=>a[0].localeCompare(b[0])).map(([id,name])=>
                `<label><input type="checkbox" name="Games-brands" value="${esc(name)}" ${chosen.has(id)?"checked":""}> ${esc(name)}</label>`).join("")}</div>`;
    }
    root.oninput=e=>{
        if (e.target.matches("[data-find-game]")) {
            for (const label of root.querySelectorAll(".ca-games label")) label.hidden=!key(label.textContent).includes(key(e.target.value));
        }
    };
    function rulePanel(category) {
        const rule = data.policy.rules.find(r => r.category === category);
        return `<fieldset data-category="${category}"><legend><label><input name="${category}" type="checkbox" ${rule ? "checked" : ""}> ${category==="Data"?"Paket Data":esc(category)}</label></legend>
            ${category==="Data"?"<p>Hanya isi ulang langsung. Periksa tiap paket baru sebelum tayang.</p>":""}
            <div class="ca-tags">${data.brands[category].map(brand => `<label>
                <input type="checkbox" name="${category}-brands" value="${esc(brand)}"
                    ${!rule?.brands.length || rule.brands.includes(brand) ? "checked" : ""}> ${esc(brand)}</label>`).join("")}</div>
            ${category==="Games"?extraGames(rule):""}</fieldset>`;
    }

    function priceSource() {
        const categories = new Set([...data.policy.rules, ...(data.policy.channels || [])].map(r=>r.category));
        const labels = [...categories].map(category=>category+" · "+((data.smart_categories||[]).includes(category)?"Smart Pricing":"Markup"));
        return `<div class="ca-guide"><strong>Harga jual</strong><p>${esc(labels.join("  /  "))}</p>
            ${hasPermission("finance:view") ? '<button type="button" data-action="finance">Atur harga di Finance</button>' : "Owner mengatur harga di Finance."}</div>`;
    }
    function exclusions(s) {
        const reasons=Object.entries(s.exclusions || {});
        if (!s.excluded) return "";
        const help = reason => reason.includes("belum didukung") ? "Cek provider di Atur kategori dan pemasok." : reason.includes("Kategori") ? "Periksa pilihan di Atur kategori dan pemasok." :
          reason.includes("buyer") ? "Periksa status produk di akun buyer." :
          reason.includes("pemasok") ? "Cek status di Digiflazz atau pilih pemasok lain." :
          reason.includes("gangguan") ? "Tunggu jam gangguan berakhir." :
          reason.includes("jadwal") ? "Periksa format jam mulai dan selesai pada baris produk." : "Lihat alasan di tiap produk.";
        return `<details class="ca-why" ${!s.selected?"open":""}><summary>${s.excluded} penawaran disisihkan · lihat penyebab</summary>
        ${reasons.map(([reason,n])=>`<div><b>${Number(n)} × ${esc(reason)}</b><small>${help(reason)}</small></div>`).join("") || "<p>Ringkasan muncul setelah penghitungan berikutnya.</p>"}
        <button type="button" data-action="excluded">Lihat yang disisihkan</button></details>`;
    }
    function sellerTag(key,value){
        return `<button type="button" data-remove-seller title="Hapus dari daftar"><input type="hidden" name="${key}" value="${esc(value)}">${esc(value)} ×</button>`;
    }
    root.onchange=e=>{
        const panel=e.target.closest("[data-group]");
        if (panel) {
            const group=data.target_groups[panel.dataset.group];
            const all=panel.querySelector("[data-all]");
            const boxes=[...panel.querySelectorAll("[data-pick]")];
            if (e.target===all) boxes.forEach(box=>box.checked=all.checked);
            const count=boxes.filter(b=>b.checked).length;
            all.checked=count===boxes.length;
            all.indeterminate=count>0 && !all.checked;
            const mode=group.options[panel.querySelector("[data-format]").value];
            panel.querySelector(".ca-example").textContent=targetNames[mode] || "Pilih format untuk melihat contohnya.";
            const apply=panel.querySelector("button");
            apply.textContent=count>500?"Pilih maksimal 500":"Setujui format ("+count+")";
            apply.disabled=!mode || !count || count>500 || data.stale || data.busy;
            return;
        }
        if (e.target.matches("[data-category-choice]")) {
            const box=e.target.closest("[data-channel]");
            box.querySelector("input[type=text]").hidden=!!e.target.value;
            box.querySelector("input[type=checkbox]").checked=true;
            return;
        }
        if (e.target.matches("input[type=checkbox]:checked")) {
            const box=e.target.closest("[data-category]");
            if (box) box.querySelector("legend input").checked=true;
        }
        if(!e.target.matches("[data-seller-select]")||!e.target.value)return;
        const box=e.target.closest("[data-sellers]"), value=e.target.value;
        const normalize=v=>v.trim().toLowerCase().replace(/\s+/g," ");
        e.target.value="";
        if([...root.querySelectorAll("[data-sellers] input")].some(i=>normalize(i.value)===normalize(value)))
            return officeInfo("Pemasok sudah dipilih. Hapus dulu dari daftar sebelumnya.");
        box.querySelector("[data-list]").insertAdjacentHTML("beforeend",sellerTag(box.dataset.sellers,value));
    };
    const deliveryNames = {pln:"Token PLN", wallet:"E-Wallet", voucher:"Voucher Game"};
    function channelRows() {
        const saved = (data.policy.channels || []).filter(v=>!moved(v));
        const rows = saved.concat((data.summary.unmapped || []).map(v=>({source:v.category,brand:v.brand})));
        return rows.flatMap(v=>{
            const source = v.source.trim().toLowerCase().replace(/\s+/g," ");
            const kind = v.kind || Object.keys(data.channel_sources || {}).find(k=>data.channel_sources[k].includes(source));
            if (!kind || moved(v)) return [];
            const name = v.category || (kind==="voucher" && /vidio|viu|wetv|streaming|video|netflix/i.test(v.brand+" "+source) ? "Voucher Streaming" : deliveryNames[kind]);
            const choices = new Set([name,deliveryNames[kind],...saved.filter(x=>x.kind===kind).map(x=>x.category)]);
            if (kind==="voucher") choices.add("Voucher Streaming");
            return [`<fieldset data-channel data-source="${esc(v.source)}" data-brand="${esc(v.brand)}" data-kind="${esc(kind)}">
                <legend><label><input type="checkbox" ${v.kind?"checked":""}> ${esc(v.brand)}</label></legend>
                <small>${esc(v.source)} · ${kind==="pln"?"Nomor meter":kind==="wallet"?"Nomor HP tujuan":"Kode digital di detail pesanan"}</small>
                <label>Kategori di toko<select data-category-choice>
                ${[...choices].map(label=>`<option>${esc(label)}</option>`).join("")}
                <option value="">+ Buat kategori baru</option></select></label>
                <label><input hidden type="text" aria-label="Nama kategori baru" maxlength="40" placeholder="Nama kategori baru"></label></fieldset>`];
        }).join("");
    }
    function gameResults() {
        const buttons=(data.summary.game_sources || []).map((game,i)=>{
            const totals=Object.entries(game.statuses || {}).map(([s,n])=>n+" "+labels[s].toLowerCase());
            if (!totals.length) return "";
            return `<button type="button" data-action="game-result" data-row="${i}">${esc(game.brand)} · ${esc(totals.join(", "))}</button>`;
        }).join("");
        return buttons ? `<details class="ca-why" ${showResults?"open":""}><summary>Hasil seleksi provider game tambahan</summary>
            <p>Pilih provider untuk melihat alasan atau menyetujui isi ulang. Produk terpilih tampil saat penjualan aktif dan harga masih berlaku.</p>
            <div class="ca-row">${buttons}</div></details>` : "";
    }
    let showResults=false;
    function settings() {
        const p = data.policy;
        return `<details class="ca-config"><summary>Atur kategori dan pemasok</summary>
            <form id="ca-rules">

                <p>Centang provider di kategori yang kamu mau, lalu simpan. Produk yang lolos mengikuti aturan publikasi. Cek produk yang perlu persetujuan di bawah.</p>
                <div class="ca-groups">${Object.keys(data.brands).map(rulePanel).join("")}</div>
                <details><summary>Voucher, dompet digital dan token PLN</summary>
                <p>Pilih kategori yang sudah ada atau buat kategori baru untuk jenis pengiriman yang sama. Tinjau produk sebelum tayang.</p>
                <p>Harga mengikuti Finance jika semua kategori dipilih dan Smart Pricing aktif. Jika tidak, markup 5% atau minimal Rp1.500, dibulatkan ke atas per Rp100.</p>
                <div class="ca-groups">${channelRows() || "<p>Belum ada sumber baru. Tambahkan voucher, token PLN atau e-wallet di Digiflazz lalu ambil harga.</p>"}</div>
                <p>Untuk tagihan bulanan, buka Produk → Produk manual → Tagihan PPOB.</p></details>
                <div class="ca-fields">
                    ${field("interval_minutes","Interval (menit)",p.interval_minutes,5,720)}
                    ${field("min_success","Sukses min. (%)",p.min_success,0,100)}
                    ${field("min_samples","Min. transaksi",p.min_samples,1,1000)}
                </div>
                <p>Pilih pemasok dari hasil yang tampil di halaman ini. Urutan prioritas berlaku meski harga lebih mahal. Kosongkan untuk memilih harga termurah.</p>
                <div class="ca-fields">
                    ${["preferred","blocked"].map(key=>`<div data-sellers="${key}"><label>${key==="preferred"?"Prioritas":"Blokir"}<select data-seller-select>
                    <option value="">Pilih pemasok…</option>${[...new Set(data.items.map(i=>i.seller).filter(Boolean))].map(v=>`<option value="${esc(v)}">${esc(v)}</option>`).join("")}</select></label>
                    <div data-list>${p[key].map(v=>sellerTag(key,v)).join("")}</div></div>`).join("")}
                </div>
                <button class="ca-primary">Simpan dan hitung ulang</button>
            </form></details>`;
    }

    const targetNames = {
        uidserver: "UID | Server · 123456 dan 007 dikirim sebagai 123456|007",
        zone: "User ID + Zone ID · 123456 dan 007 dikirim sebagai 123456007",
        serverjoin: "UID + ID server · 123456 dan 007 dikirim sebagai 123456007",
        numeric: "ID pemain · angka saja",
        openid: "Open ID · satu kolom",
        riot: "Riot ID · nama#tag",
        player: "ID pemain · satu kolom tanpa server",
    };
    function targetPanel() {
        const groups = data.target_groups || [];
        if (!owner || !groups.length) return "";
        return `<details class="ca-why ca-targets">
            <summary>Tujuan game · ${groups.length} kelompok perlu dicek</summary>
            <p>Semua halaman katalog · Kelompok dipisah menurut game, pemasok, tipe dan petunjuk. Cocokkan dengan Digiflazz. Hanya nominal yang dicentang akan disetujui.</p>
            ${groups.map((g,i)=>{
                const modes = Object.entries(g.options);
                const detected = g.basis==="description" ? "Dari deskripsi" : g.basis==="provider" ? "Dari profil game" : "Pilih manual";
                return `<details class="ca-target" data-group="${i}">
                    <summary>${esc(g.brand)} · ${g.offers.length} penawaran
                        <small>${esc(g.seller)} · ${esc(g.variant || "Umum")} · ${detected}</small>
                    </summary>
                    <p>${g.hint ? "Petunjuk Digiflazz · "+esc(g.hint) : "API tidak mencantumkan format. Cek petunjuk di panel Digiflazz."}</p>
                    <label>Format tujuan<select data-format>
                        ${modes.length>1?'<option value="">Pilih sesuai petunjuk</option>':""}
                        ${modes.map(([action,mode])=>`<option value="${esc(action)}">${esc(targetNames[mode].split(" · ")[0])}</option>`).join("")}
                    </select></label>
                    <p class="ca-example" aria-live="polite">${modes.length===1?esc(targetNames[modes[0][1]]):"Pilih format untuk melihat contohnya."}</p>
                    <label><input type="checkbox" data-all> Pilih semua dalam kelompok ini</label>
                    <div class="ca-target-list">${g.offers.map((o,j)=>`<label>
                        <input type="checkbox" data-pick="${j}"><span>${esc(o.name)}<small>${esc(o.sku)} · Modal ${rupiah(o.cost)}</small></span>
                    </label>`).join("")}</div>
                    <button type="button" class="ca-primary" data-action="targets" disabled>Setujui format (0)</button>
                </details>`;
            }).join("")}
        </details>`;
    }

    function offer(item, index) {
        const raw = item.raw;
        const btn = (action, title) => `<button type="button" data-action="${action}" data-row="${index}">${title}</button>`;
        const controls = owner ? [
            item.status === "pending" && !data.stale ? btn("approve_new","Setujui produk") : "",
            item.separate ? btn("separate",item.game_target?"Tinjau isi ulang":item.kind?"Tinjau produk":item.category==="Data"?"Tinjau paket":"Jual terpisah") : "",
            item.previous ? btn("approve_price","Setujui perubahan") : "",
            item.decision ? btn("reset","Atur ulang") : "",
            item.status !== "blocked" ? btn("block","Blokir penawaran") : "",
        ].join("") : "";
        return `<article class="ca-offer">
            <div><strong>${esc(item.name || "Tanpa nama")}</strong>
                <small>${esc(item.brand)} · ${esc(raw.type || "Tanpa tipe")} · ${esc(item.sku || "Tanpa SKU")}</small>
                ${item.game_target && (!item.target_options || Object.keys(item.target_options).length===1) ? '<small><b>Tujuan</b> · '+esc(targetNames[item.game_target])+'</small>' : ""}
                ${item.game_target && (!raw.desc || raw.desc === item.name || raw.desc === "-") ? "<small>Cek petunjuk tujuan di panel Digiflazz sebelum menyetujui.</small>" : ""}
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
                ${/jadwal|gangguan/i.test(item.reason) ? `<small>Jadwal WIB · ${esc(raw.start_cut_off || "kosong")} – ${esc(raw.end_cut_off || "kosong")}</small>` : ""}
                <div class="ca-row">${controls}</div>
            </div>
        </article>`;
    }

    function controls() {
        const cards = [
            ["sync", "Sinkronisasi harga", data.sync_enabled,
                data.sync_enabled ? "Ambil harga dan stok setiap "+data.policy.interval_minutes+" menit." : "Ambil harga manual. Produk disembunyikan saat harga kedaluwarsa."],
            ["publish", "Publikasi produk baru", data.publish_new,
                data.publish_new ? "Produk baru yang lolos otomatis disetujui." : "Produk baru perlu persetujuan. Produk lama tetap dikelola."],
            ["sales", "Penjualan Digiflazz", data.enabled,
                data.enabled ? "Produk yang disetujui dan masih valid bisa tayang." : "Semua produk Digiflazz disembunyikan. Produk manual tetap terpisah."],
        ];
        return '<div class="ca-controls">'+cards.map(([key,title,on,hint]) => {
            const disabled = !on && (!data.available || (key !== "sync" && data.busy)
                || (key === "sales" && (!data.summary.selected || data.stale)));
            return `<section><strong>${title}</strong>
                ${owner ? `<button type="button" role="switch" aria-label="${title}" aria-checked="${!!on}"
                    data-action="${key}_${on ? "off" : "on"}" ${disabled ? "disabled" : ""}>
                    ${on ? "Aktif" : "Mati"}</button>` : `<span>${on ? "Aktif" : "Mati"}</span>`}
                <small>${hint}</small></section>`;
        }).join("")+"</div>";
    }

    function render() {
        const s = data.summary;
        const pages = Math.max(1, Math.ceil(data.total / 40));
        const cooling = data.next_fetch && Date.parse(data.next_fetch) > Date.now();
        root.innerHTML = `<header class="ca-row">
            <div class="ca-grow"><div class="ca-kicker">DIGIFLAZZ &nbsp; / &nbsp; PRABAYAR</div>
            <h2>Kontrol katalog</h2></div>
            <button data-action="reload">Muat ulang</button>
            ${owner ? `<button data-action="refresh" class="ca-primary" ${!data.available || data.busy || cooling ? "disabled" : ""}>${data.busy ? "Mengambil…" : "Ambil harga"}</button>` : ""}
        </header>
        ${data.error ? `<div class="ca-note" role="alert"><strong>Harga belum diperbarui</strong><p>${esc(adminNotice(data.error))}</p>
            <span>${data.source_at ? "Data terakhir tetap tersimpan." : "Belum ada harga tersimpan."} ${cooling ? "Coba lagi "+date(data.next_fetch)+"." : ""}</span>
            ${hasPermission("api:monitor") ? '<button type="button" onclick="loadApiMonitor()">Periksa API</button>' : ""}</div>` : ""}
        ${controls()}
        ${owner && data.funds ? `<div class="ca-guide"><strong>Dana Digiflazz</strong>
        <p>Saldo ${rupiah(data.funds.balance)} · Pesanan berjalan ${rupiah(data.funds.committed)} · Cadangan ${rupiah(data.funds.floor)} · Bisa dipakai ${rupiah(data.funds.available)}</p>
        <small>${data.funds.balance==null?"Saldo belum terbaca. Cek izin saldo dan koneksi Digiflazz.":data.funds.committed==null?"Ada pesanan tanpa modal. Periksa transaksi yang belum selesai.":"Saldo diperiksa lagi sebelum pelanggan membayar. Muat ulang untuk memperbarui ringkasan setiap 30 detik."}</small></div>` : ""}
        <p>Terakhir diambil ${date(data.source_at)}${data.next_fetch ? " · "+(data.sync_enabled ? "Jadwal berikutnya " : "Bisa diambil lagi ")+ date(data.next_fetch) : ""}${data.valid_until ? " · Harga berlaku sampai "+date(data.valid_until) : ""}</p>
        ${!data.available ? '<p class="ca-note">Akses harga belum aktif di server. Aktifkan DIGIFLAZZ_CATALOG_PRICE_LIST_ENABLED untuk membaca daftar akun buyer.</p>' : ""}
        ${data.stale ? '<p class="ca-note">Harga kedaluwarsa. Ambil harga baru agar produk bisa tayang.</p>' : ""}
        <div class="ca-summary">${[["Penawaran",s.total],["Terpilih",s.selected],["Terbit",data.published],["Perlu dicek",s.review]].map(([label,n]) =>
            `<div><span>${label}</span><strong>${(n || 0).toLocaleString("id-ID")}</strong></div>`).join("")}</div>
        <p>Penawaran berasal dari daftar harga terakhir. Satu produk bisa punya beberapa pemasok. Produk lama yang tidak lagi terbit tetap tercatat di menu Produk.</p>
        <small>${Object.entries(labels).filter(([k])=>s[k]).map(([k,v])=>v+" "+Number(s[k])).join(" · ")}</small>
        ${targetPanel()}
        ${gameResults()}
        ${exclusions(s)}
        ${s.unmapped_total ? `<details class="ca-why"><summary>Belum dipetakan · ${Number(s.unmapped_total)} penawaran</summary>
          <p>Buka Atur kategori dan pemasok. Pilih game isi ulang di Games. Daftar ini menampilkan 100 kelompok terbanyak.</p>
          ${s.unmapped.map((v,i)=>`<button type="button" data-action="inspect-brand" data-row="${i}">${esc(v.category)} · ${esc(v.brand)} (${Number(v.count)})</button>`).join(" ")}
        </details>` : ""}
        <div class="ca-guide">
            <strong>${!data.available ? "Akses harga belum aktif" : data.busy ? "Mengambil penawaran…" : !data.source_at || data.stale ? "Ambil harga terbaru untuk mulai" :
                !s.selected && s.pending ? "Setujui produk atau aktifkan publikasi otomatis" :
                !s.selected ? "Periksa aturan kategori dan pemasok" :
                !data.enabled ? "Aktifkan Penjualan Digiflazz untuk menampilkan produk terpilih" :
                !data.sync_enabled ? "Penjualan aktif dengan harga terakhir" : "Harga produk lama diperbarui otomatis"}</strong>
            ${!owner ? "<p>Hanya owner yang bisa mengubah kontrol dan menyetujui produk.</p>" : ""}
            ${s.review ? `<button type="button" data-action="review">Perlu dicek (${s.review})</button>` : ""}
            ${s.pending ? `<button type="button" data-action="pending">Menunggu persetujuan (${s.pending})</button>` : ""}
            ${hasPermission("products:manage") ? '<button type="button" data-action="products">Lihat produk Digiflazz di toko</button>' : ""}
        </div>
        ${data.enabled ? `<p>Perhitungan terakhir mengubah ${s.repriced || 0} harga, mengganti ${s.switched || 0} pemasok dan menyembunyikan ${s.hidden || 0} produk.</p>` :
            ""}
        ${priceSource()}
        ${owner ? settings() : ""}
        ${status==="pending" ? '<p>Menunggu persetujuan produk baru. Periksa harga dan pemasok sebelum menyetujui.</p>' : ""}
        <form id="ca-filter" class="ca-row">
            <input aria-label="Cari penawaran" type="search" class="ca-grow" placeholder="Cari produk, SKU atau pemasok" name="q" maxlength="150" value="${esc(q)}">
            <select name="status" aria-label="Status penawaran"><option value="">Semua status</option>
                ${Object.entries(labels).map(([v,label]) => `<option value="${v}" ${status === v ? "selected" : ""}>${label} (${s[v] || 0})</option>`).join("")}
            </select><button>Cari</button>
        </form>
        <div>${data.items.map(offer).join("") || `<p class="ca-empty">${s.total ? "Tidak ada hasil di daftar harga terakhir. Pilih Semua status lalu cari SKU buyer atau nama merek. Cek juga jadwal sinkronisasi." : "Belum ada daftar harga. Ambil harga untuk melihat hasil seleksi."}</p>`}</div>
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
        const rules = Object.keys(data.brands).filter(c => f.has(c)).map(category => {
            const brands = f.getAll(category+"-brands");
            if (!brands.length) throw new Error("Pilih merek untuk kategori "+category+".");
            return {...data.policy.rules.find(r=>r.category===category),category,brands};
        });
        if (!rules.length) throw new Error("Pilih minimal satu kategori.");
        const names = key => f.getAll(key).map(v => v.trim()).filter(Boolean);
        const channels = Array.from(form.querySelectorAll("[data-channel]"))
            .filter(el=>el.querySelector("input[type=checkbox]").checked)
            .map(el=>({...el.dataset, category:el.querySelector("select").value || el.querySelector("input[type=text]").value.trim().replace(/\s+/g," ")}));
        for (const v of channels) {
            delete v.channel;
            if (!/^[a-z0-9][a-z0-9 &.-]{0,39}$/i.test(v.category) || /^(all|games?|pulsa|data|paket data|ppob|pascabayar)$/i.test(v.category))
                throw Error("Isi nama kategori baru untuk "+v.brand+" dengan huruf dan angka.");
        }
        if (data.policy.channels?.some(moved) && !f.has("Games") && form.querySelector(".ca-games input:checked"))
            throw Error("Aktifkan Games untuk memindahkan provider dari voucher atau hapus centang providernya.");
        return {rules, channels, preferred:names("preferred"), blocked:names("blocked"),
            interval_minutes:+f.get("interval_minutes"), max_increase:data.policy.max_increase,
            min_success:+f.get("min_success"), min_samples:+f.get("min_samples")};
    }

    async function load(action, body) {
        if (busy) return;
        busy = true;
        root.inert = true;
        root.setAttribute("aria-busy","true");
        try {
            if (action === "refresh") {
                const trigger = root.querySelector('[data-action="refresh"]');
                if (trigger) trigger.textContent = "Mengambil…";
            }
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
            if (action === "refresh") {
                try {
                    const current = await api(endpoint + "?" + new URLSearchParams({q,status,page}));
                    if (Array.isArray(current?.items) && current.summary) {
                        data = current;
                        render();
                        if (data.error || data.busy) return;
                    }
                } catch { /* Keep the previous table when the tunnel is unavailable. */ }
                const trigger = root.querySelector('[data-action="refresh"]');
                if (trigger) trigger.textContent = "Ambil harga";
            }
            const note = document.createElement("div");
            note.className = "ca-note";
            note.dataset.failure = "1";
            note.setAttribute("role","alert");
            note.textContent = adminNotice(err.message,err.status);
            root.querySelector("[data-failure]")?.remove();
            root.prepend(note);
            note.scrollIntoView({block:"nearest"});
        } finally {
            root.inert = false;
            root.removeAttribute("aria-busy");
            busy = false;
        }
    }

    root.onsubmit = async e => {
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
                if (!data.enabled || await officeConfirm("Terapkan aturan baru ke produk yang sedang dijual?"))
                {
                    showResults=true; q=""; status=""; page=1;
                    await load("change",{action:"policy",revision:data.revision,policy});
                    root.querySelector("[data-failure], .ca-summary")?.scrollIntoView({block:"center"});
                }
            } catch (err) { showError(err,"Periksa aturan harga."); }
        }
    };
    root.onclick = async e => {
        const remove=e.target.closest("[data-remove-seller]");
        if(remove && owner && !busy)return remove.remove();
        const button = e.target.closest("[data-action]");
        if (!button || busy) return;
        const action = button.dataset.action;
        if (["prev","next","reload"].includes(action)) {
            page += action === "prev" ? -1 : action === "next" ? 1 : 0;
            void load();
            if (action !== "reload") root.querySelector("#ca-filter").scrollIntoView({block:"start"});
            return;
        }
        if (action === "game-result") {
            q=data.summary.game_sources[button.dataset.row].brand;
            page=1; status="";
            void load().then(()=>root.querySelector("#ca-filter")?.scrollIntoView({block:"start"}));
            return;
        }
        if (action === "inspect-brand") {
            q = data.summary.unmapped[button.dataset.row].brand.slice(0,150);
            page = 1; status = "excluded";
            void load().then(() => root.querySelector("#ca-filter")?.scrollIntoView({block:"start"}));
            return;
        }
        if (action === "review" || action === "pending" || action === "excluded") {
            q = ""; page = 1; status = action;
            void load().then(() => root.querySelector("#ca-filter")?.scrollIntoView({block:"start"}));
            return;
        }
        if (action === "finance") return window.loadReports(true);
        if (action === "products") return void window.loadProducts(true);
        if (!owner) return;
        if (action === "refresh") return void load("refresh");
        if (action==="targets") {
            const panel=button.closest("[data-group]");
            const group=data.target_groups[panel.dataset.group];
            const op=panel.querySelector("[data-format]").value;
            const keys=[...panel.querySelectorAll("[data-pick]:checked")].map(b=>group.offers[b.dataset.pick].key);
            const revision=data.revision;
            if (group.options[op] && keys.length && await officeConfirm(
                group.brand+" · "+group.seller+" · "+keys.length+" penawaran. "+targetNames[group.options[op]]+
                ". Sudah cocok dengan Digiflazz? Produk yang lolos pemeriksaan harga mengikuti pengaturan publikasi toko.")) {
                await load("change",{action:op,keys,revision});
                const next=root.querySelector(".ca-targets");
                if (next) next.open=true;
            }
            return;
        }
        const item = data.items[button.dataset.row];
        if (action === "separate" && item?.target_options && (Object.keys(item.target_options).length>1 || !item.target_options.separate)) {
            const choices = Object.fromEntries(Object.entries(item.target_options).map(([op,mode])=>[op,targetNames[mode]]));
            const answer = await officeForm("Tinjau isi ulang",
                [["format","Format tujuan di Digiflazz",choices]], "Setujui format",
                item.name+" · "+item.seller+" · "+item.sku+". "+(item.raw.desc || "")+". Cek petunjuk di panel Digiflazz. Pilih hanya jika urutan dan pemisah cocok. Kalau ragu, batalkan.");
            if (answer?.format) void load("change",{action:answer.format,revision:data.revision,key:item.key});
            return;
        }
        const prompts = {
            sync_on:"Perbarui harga dan stok berkala? Pengaturan publikasi dan penjualan tetap sama.",
            sync_off:"Hentikan pengambilan berkala? Produk lama tetap tayang selama harga valid. Ambil harga manual sebelum kedaluwarsa.",
            publish_on:"Setujui otomatis semua produk baru yang lolos, termasuk yang menunggu? Jika penjualan aktif, produk valid bisa langsung tayang.",
            publish_off:"Minta persetujuan untuk produk baru? Produk yang sudah terbit tetap mengikuti pengaturan penjualan.",
            sales_on:"Tayangkan "+data.summary.selected+" produk terpilih yang valid?"+(data.sync_enabled ? "" : " Sinkronisasi mati, harga harus diperbarui manual."),
            sales_off:"Sembunyikan semua produk Digiflazz? Pesanan yang belum terkirim bisa tertahan. Sinkronisasi dan produk manual tidak berubah.",
            approve_new:"Setujui "+item?.name+" dengan harga saat ini "+rupiah(item?.price)+"? Jika penjualan aktif, produk bisa langsung tayang. Harga dan pemasok bisa berubah mengikuti aturan.",
            separate:item?.game_target ? item.name+" · "+item.seller+"\nFormat toko · "+targetNames[item.game_target]+"\nDigiflazz · "+(item.raw.desc||"Tanpa deskripsi")+"\nSudah cocok dengan petunjuk pengisian di Digiflazz? Setujui hanya jika format dan nominal sesuai." : item?.kind ? item.name+" · "+item.brand+" · "+(item.raw.desc||"Tanpa deskripsi")+". "+item.reason+". Setujui sesuai aturan publikasi?" : item?.category==="Data" ? "Terbitkan sesuai aturan toko? "+item.name+" · "+(item.raw.desc||"Tanpa deskripsi")+". Pastikan paket dikirim langsung ke nomor HP, kuota, wilayah dan masa aktif sesuai." : "Jual "+item?.name+" sebagai produk tersendiri dari "+item?.seller+"? Pastikan varian dan tujuan sudah sesuai.",
            block:"Keluarkan SKU "+item?.sku+" dari pilihan pemasok?",
            reset:"Hapus keputusan manual untuk SKU "+item?.sku+"?",
            approve_price:"Setujui perubahan harga jual "+rupiah(item?.previous)+" menjadi "+rupiah(item?.price)+"?",
        };
        if (prompts[action] && await officeConfirm(prompts[action])) void load("change",{action,revision:data.revision,key:item?.key});
    };
    root.textContent = "Memuat katalog otomatis…";
    await load();
};
