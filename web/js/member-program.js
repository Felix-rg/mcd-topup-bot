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

    function campaign(row, index) {
        const blocked = row.claimed ? "Sudah diklaim" : row.taken >= row.quantity ? "Kuota habis" :
            row.progress < row.goal ? (row.goal - row.progress) + " transaksi lagi" : "";
        return `<article><div style="width:100%"><b>${esc(row.title)}</b> · ${row.audience==="partner"?"Mitra":"Member"}
            <small>${row.goal} transaksi mulai ${money(row.qualifying)} per pesanan</small>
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
            body.innerHTML = `<h6>Hadiah member</h6>
                ${data.programs.length?'<small>Pesanan sukses tanpa potongan sejak program dimulai dihitung otomatis. Klaim satu kali selama kuota tersedia.</small>':"<small>Belum ada program aktif.</small>"}
                ${data.programs.map(campaign).join("")}
                <h6>Reseller</h6>${reseller(data)}`;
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
        if ("sale" in form.dataset) {
            submit("partner/"+encodeURIComponent(data.orders[form.dataset.sale].id)+"/sale",
                {price:form.elements.price.valueAsNumber}, "Harga jual tersimpan.");
        } else submit("partner", {shop:form.elements.shop.value.trim()}, "Pengajuan terkirim.");
    };
})();
