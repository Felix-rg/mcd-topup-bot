// Loaded on demand inside the signed-in customer's wallet.
(() => {
    const root = document.getElementById("memberProgram");
    if (!root) return;
    const body = root.querySelector("[data-member]");
    const notice = root.querySelector('[role="status"]');
    const esc = s => escapeHtml(String(s ?? ""));
    const money = formatCurrency;
    const endDate = s => new Date(s.replace(" ", "T").replace(/Z?$/, "Z")).toLocaleString("id-ID", {
        timeZone:"Asia/Jakarta", dateStyle:"medium", timeStyle:"short"
    }) + " WIB";
    let version = 0, page = 1, data;

    window.resetProgram = function() {
        version++;
        data = null;
        page = 1;
        root.hidden = true;
        root.open = false;
        body.inert = false;
        body.textContent = notice.textContent = "";
    };
    window.showProgram = function() {
        root.hidden = trialStore || !customerToken;
        if (root.open && !root.hidden) render();
    };
    root.addEventListener("toggle", window.showProgram);

    function profile(p) {
        const invite = p.invite;
        return `<div class="lx-tier"><small>Aktivitas 30 hari terakhir</small><strong>${esc(p.level)}</strong>
            <span>${p.count} pesanan sukses · ${p.next ? p.remaining+" lagi ke "+esc(p.next) : "Tingkat tertinggi"}</span>
            <small>Bronze 0 · Silver 5 · Gold 15 · Platinum 30</small>
            <small>Harga khusus muncul otomatis saat checkout jika ada program yang cocok.</small></div>
            ${invite?`<h6>Undang teman</h6>
            <small>Bagikan kode kepada teman sebelum mereka memesan. Cek syarat hadiah di bawah.</small>
            ${invite.code?`<article>Kode kamu <strong>${esc(invite.code)}</strong></article>`:
                `<button type="button" data-invite ${p.count?"":"disabled"}>${p.count?"Buat kode undangan":"Selesaikan satu pesanan dulu"}</button>`}
            ${invite.can_join?`<form class="lx-calc" data-referral><label>Punya kode teman?<input name="code" required pattern="[0-9a-fA-F]{12}" maxlength="12" autocapitalize="characters" autocomplete="off"></label><button>Gunakan</button></form>`:""}`:""}
            <details><summary>Tujuan favorit &amp; terbaru (${p.destinations.length})</summary>
            <small>Pesanan sukses dari akunmu. Periksa kembali tujuan, harga dan metode bayar saat mengulang.</small>
            ${p.destinations.map((r,i)=>`<article><div><b>${esc(r.name)}</b>
                <small>${esc(r.provider)} · •••${esc(r.target_id.slice(-4))}</small></div>
                <div class="lx-flow"><button type="button" data-pin="${i}" aria-pressed="${Boolean(r.pinned)}">${r.pinned?"Lepas favorit":"Favorit"}</button>
                <button type="button" data-repeat="${i}">Isi lagi</button></div></article>`).join("")}
            </details>`;
    }

    function repeat(row) {
        const item = catalogReady && findCheckoutProduct(row.nominal);
        if (!item || (item.game_target || item.delivery || item.category)!==row.mode || item.temporarily_unavailable) {
            notice.textContent="Produk atau format tujuan berubah. Pilih kembali dari katalog.";
            return;
        }
        const modal = document.getElementById("customerAccountModal");
        const token = customerToken;
        modal.addEventListener("hidden.bs.modal",()=>{
            if (token !== customerToken || trialStore) return;
            document.getElementById("promo_code").value="";
            visitPromoCatalog("/#produk-section?sku="+encodeURIComponent(row.nominal));
            const uid = document.getElementById("user_id"), zone = document.getElementById("zone_id");
            if (!uid || selectedProduct?.sku !== row.nominal || !!zone !== Boolean(row.split_at)) return;
            uid.value = zone ? row.target_id.slice(0,row.split_at) : row.target_id;
            if (zone) zone.value = row.target_id.slice(row.split_at + (row.mode==="uidserver"?1:0));
            if (getCheckoutQuoteContext().targetId !== row.target_id) {
                uid.value="";
                if(zone)zone.value="";
            }
            uid.dispatchEvent(new Event("input",{bubbles:true}));
            uid.focus();
        },{once:true});
        bootstrap.Modal.getOrCreateInstance(modal).hide();
    }

    function campaign(row, index) {
        const blocked = row.claimed ? "Sudah diklaim" : row.taken >= row.quantity ? "Kuota habis" :
            row.progress < row.goal ? (row.goal - row.progress) + (row.audience==="referral"?" teman lagi":" transaksi lagi") : "";
        return `<article><div style="width:100%"><b>${esc(row.title)}</b> · ${row.audience==="partner"?"Mitra":row.audience==="referral"?"Undang teman":"Member"}
            <small>${row.goal} ${row.audience==="referral"?"teman baru, masing-masing belanja":"transaksi"} mulai ${money(row.qualifying)}</small>
            <progress aria-label="Progres transaksi" value="${row.progress}" max="${row.goal}"></progress>
            <small>${row.progress} selesai · Sisa ${row.quantity-row.taken} voucher</small>
            <strong>Potongan ${money(row.amount)}</strong>
            <small>Min. belanja ${money(row.minimum)} · Berlaku hingga ${endDate(row.expires_at)}</small></div>
            <button type="button" data-claim="${index}" ${blocked?"disabled":'class="lx-main"'}>${blocked||"Klaim voucher"}</button></article>`;
    }

    function reseller({partner, orders, totals, more}) {
        if (!partner) return `<p>Jual kembali produk LIXAFA dan catat margin tiap pesanan. Setelah disetujui, kamu bisa ikut program khusus mitra.</p>
            <form class="lx-calc"><label>Nama toko<input name="shop" required minlength="3" maxlength="60" placeholder="Nama usahamu"></label>
            <button type="submit">Ajukan</button></form>`;
        const name = `<b>${esc(partner.shop)}</b>`;
        if (partner.status !== "active") return name + (partner.status === "pending" ?
            " · Menunggu persetujuan" : " · Nonaktif. Hubungi LIXAFA Care untuk bantuan.");
        return name + ` · Aktif<div class="lx-kpis">
            <div class="lx-metric">Penjualan (${totals.count})<b>${money(totals.sales)}</b></div>
            <div class="lx-metric">Margin kotor<b>${money(totals.margin)}</b></div></div>
            <p>Pesan seperti biasa. Setelah sukses, catat harga jualmu di sini. Margin dihitung dari harga jual dikurangi total yang kamu bayar.</p>
            <small>Hanya pesanan sejak aktivasi terakhir. Catatan ini tidak mengubah saldo atau tagihan.</small>
            ${orders.map((r,i)=>`<article><div><b>${esc(r.product||r.nominal)}</b><small>${esc(r.id)} · Modal ${money(r.amount)}</small></div>
            <form class="lx-calc" data-sale="${i}">
            <label>Harga jual (Rp)<input type="number" min="1" max="1000000000" required name="price" inputmode="numeric" value="${r.selling_price??""}"></label>
            <button type="submit">Simpan</button><small>Margin <output>${r.selling_price?money(r.selling_price-r.amount):"—"}</output></small>
            </form></article>`).join("")||"<p>Pesanan suksesmu akan muncul di sini.</p>"}
            <div class="lx-flow">${page>1?'<button type="button" data-page="-1">Sebelumnya</button>':""}
            ${more?'<button type="button" data-page="1">Berikutnya</button>':""}</div>`;
    }

    async function render(message="") {
        if (root.hidden || !customerToken || trialStore) return;
        const key = ++version;
        body.inert = true;
        notice.textContent = "Memuat…";
        try {
            const result = await customerFetch("/api/customer/programs?page="+page);
            if (key !== version) return;
            data = result;
            const expanded=body.querySelector("details")?.open;
            body.innerHTML = `${profile(data.profile)}<h6>Hadiah member</h6>
                ${data.programs.length?'<small>Pesanan sukses tanpa potongan sejak program dimulai dihitung otomatis. Klaim satu kali selama kuota tersedia.</small>':"<small>Belum ada program aktif.</small>"}
                ${data.programs.map(campaign).join("")}
                <h6>Reseller</h6>${data.partner?.status==="active"?"<small>"+data.profile.volume+" transaksi mitra dalam 30 hari sejak aktivasi terakhir.</small>":""}${reseller(data)}`;
            if(expanded)body.querySelector("details").open=true;
            notice.textContent = message;
        } catch (err) {
            if (key !== version) return;
            body.textContent = "";
            notice.textContent = "Gagal memuat. Tutup lalu buka lagi bagian ini.";
        } finally {
            if (key === version) body.inert = false;
        }
    }

    async function submit(path, payload, message, claim=false) {
        if (body.inert || !customerToken || root.hidden) return;
        const key = ++version;
        body.inert = true;
        notice.textContent = "Menyimpan…";
        try {
            await customerFetch("/api/customer/"+path, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(payload)});
            if (key !== version) return;
            if (claim) {
                await window.loadCustomerAccount();
                if (!root.hidden && customerToken) notice.textContent = message;
            } else await render(message);
        } catch (err) {
            if (key === version) notice.textContent = typeof err.message==="string" ? err.message : "Gagal menyimpan.";
        } finally {
            if (key === version) body.inert = false;
        }
    }
    body.onclick = e => {
        const b = e.target.closest("button");
        if (!b || body.inert) return;
        if ("invite" in b.dataset) return submit("invite",{},"Kode siap dibagikan.");
        if ("repeat" in b.dataset) return repeat(data.profile.destinations[b.dataset.repeat]);
        if ("pin" in b.dataset) {
            const row=data.profile.destinations[b.dataset.pin];
            return submit("destinations/"+encodeURIComponent(row.id),{pinned:!row.pinned},
                row.pinned?"Favorit dilepas.":"Tujuan disematkan.");
        }
        if (b.dataset.page) {
            page += Number(b.dataset.page);
            render();
        } else if ("claim" in b.dataset) {
            submit("programs/"+encodeURIComponent(data.programs[b.dataset.claim].id)+"/claim", {}, "Voucher masuk ke Dompet.", true);
        }
    };
    body.oninput = e => {
        if (e.target.name !== "price") return;
        const form = e.target.form;
        form.querySelector("output").textContent = e.target.validity.valid ?
            money(e.target.valueAsNumber-data.orders[form.dataset.sale].amount) : "—";
    };
    body.onsubmit = e => {
        e.preventDefault();
        const form = e.target;
        if ("referral" in form.dataset) {
            submit("referral",{code:form.elements.code.value.trim().toUpperCase()},"Kode teman terhubung.");
        } else if ("sale" in form.dataset) {
            submit("partner/"+encodeURIComponent(data.orders[form.dataset.sale].id)+"/sale",
                {price:form.elements.price.valueAsNumber}, "Harga jual tersimpan.");
        } else submit("partner", {shop:form.elements.shop.value.trim()}, "Pengajuan terkirim.");
    };
})();
