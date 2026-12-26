// Only public invoice metadata is kept in the panel. Credentials are never prefilled.
(() => {
    const labels = {
        tripay: {merchant_code:"Kode merchant", api_key:"API key (DEV-…)", private_key:"Private key"},
        dana: {merchant_id:"Merchant ID", store_id:"Store ID", partner_id:"Partner ID", channel_id:"Channel ID", private_key:"Private key PEM"}
    };
    let config, boxes;
    const option = (id, name) => `<option value="${escapeHtml(id)}">${escapeHtml(name)}</option>`;
    function content(key) {
        const box = boxes[key] || {}, row = box.invoice || {};
        const builtin = Object.hasOwn(labels,key);
        const ready = !builtin || box.channels?.length;
        const keyInputs = Object.entries(labels[key] || {}).map(([field,label])=>{
            const attr = `class="form-control" autocomplete="off" data-secret="${key}_${field}"`;
            return `<label class="d-block mt-2">${label}${field==="private_key" && key==="dana" ?
                `<textarea rows="3" ${attr}></textarea>` : `<input type="${field.endsWith("key")?"password":"text"}" ${attr}>`}</label>`;
        }).join("");
        return `${builtin ? `<details class="my-3" ${ready?"":"open"}>
            <summary>${ready?"Akun uji tersimpan · ganti atau lepas":"Hubungkan akun sandbox"}</summary>
            ${keyInputs}
            <p class="small mt-2">${key==="dana"?"Tes hanya memeriksa format kunci. Buat QR untuk menguji koneksi.":"Tes membaca metode pembayaran. Buat tagihan untuk memeriksa kode merchant dan private key."}</p>
            <button value="test" class="btn btn-outline-warning">Tes data</button>
            <button value="save" class="btn btn-warning">Simpan akun uji</button>
            ${ready?'<button value="remove" class="btn btn-outline-danger">Lepas akun uji</button>':""}
        </details>` : '<p class="small mt-2">Profil uji Visual API Builder. Hanya URL sandbox yang diizinkan server. Gunakan nomor pesanan untuk cek status. Tanda tangan khusus belum didukung.</p>'}
        ${ready ? `<div class="row my-2">
            <label class="col-md-6">Metode${builtin ? `<select class="form-select" data-method>${box.channels.map(c=>option(c,c)).join("")}</select>` :
                '<input class="form-control" data-method placeholder="Kode metode dari penyedia">'}</label>
            <label class="col-md-6">Nominal uji (Rp)<input type="number" class="form-control" data-amount value="10000"></label></div>
            <button value="invoice" class="btn btn-warning">Buat tagihan uji</button>` : ""}
        ${row.id ? `<section class="border p-3 rounded my-3 text-break">
            <strong>Tagihan uji terakhir · ${escapeHtml(row.status)}</strong>
            <div>${escapeHtml(row.method)} · Rp${Number(row.total).toLocaleString("id-ID")} · Ref. ${escapeHtml(row.reference)}</div>
            <small>Pesanan ${escapeHtml(row.id)}</small>
            ${row.pay_code ? `<div>Kode bayar uji <code>${escapeHtml(row.pay_code)}</code></div>` : ""}
            ${key==="tripay" ? `<div>Biaya pembeli Rp${(row.total-row.amount).toLocaleString("id-ID")}</div>` : ""}
            <p>${key==="tripay" ? (row.callback?"Callback diterima":"Belum menerima callback") + " · " : ""}Simulasikan pembayaran di panel sandbox penyedia. Jangan transfer uang.</p>
            ${/^https:\/\/(?:(?:payment|sandbox)\.)?tripay\.co\.id\/(?:sandbox\/)?checkout\/[\w-]+$/.test(row.link) ? `<a href="${escapeHtml(row.link)}" target="_blank" rel="noopener noreferrer">Buka tagihan uji</a>`:""}
            <button value="status" class="btn btn-outline-warning">Cek status</button>
        </section>` : ""}`;
    }
    window.sandboxPanel = state => {
        if (state.owner_origin && state.owner_origin !== location.origin) {
            return `<div class="alert alert-warning"><b>Uji pembayaran terkunci</b><br>Alamat dashboard berbeda. Buka alamat resmi ${escapeHtml(state.owner_origin)} atau sesuaikan LIXAFA_HOST di VPS dahulu. Jangan isi kunci di sini.</div>`;
        }
        config = state;
        boxes = {...state.sandbox};
        const options = (state.profiles || []).filter(p=>p.sandbox).map(p=>option(p.id,p.name)).join("");
        return `<details class="border border-warning rounded p-3 mb-3">
            <summary class="text-warning fw-bold">Uji pembayaran · Sandbox</summary>
            <p class="mt-2">Khusus owner. Hanya simulasi, tanpa pengiriman produk. Akun produksi dan checkout tetap seperti semula. Hanya tagihan uji terbaru per akun yang dipantau.</p>
            <form method="post" data-sbx autocomplete="off" novalidate>
            <label class="d-block">Pilih penyedia uji<select class="form-select" data-gateway>
            <option value="tripay">Tripay</option><option value="dana">DANA QRIS</option>${options}</select></label>
            <small>Gateway lain? Tambah payment gateway → Custom → Khusus sandbox.</small>
            <label class="d-block mt-2">Password owner untuk satu tindakan<input class="form-control" type="password" data-pass autocomplete="off"></label>
            <div data-body>${content("tripay")}</div><div role="status" class="text-warning mt-2"></div></form></details>`;
    };
    document.addEventListener("change", e=>{
        if (!e.target.matches("[data-sbx] [data-gateway]")) return;
        const f=e.target.form;
        f.querySelector("[data-pass]").value="";
        f.querySelector("[role=status]").textContent="";
        f.querySelector("[data-body]").innerHTML=content(e.target.value);
    });
    document.addEventListener("submit", async e=>{
        const f=e.target;
        if (!f.matches("[data-sbx]")) return;
        e.preventDefault();
        const operation=e.submitter?.value;
        if (!operation || f.dataset.busy) return;
        const get=s=>f.querySelector(s), select=get("[data-gateway]"), provider=select.value;
        const out=get("[role=status]"), pass=get("[data-pass]"), box=boxes[provider];
        if (!pass.value) { out.textContent="Isi password owner dahulu."; pass.focus(); return; }
        const payload={action:"sandbox",operation,provider,revision:config.revision,id:box?.invoice?.id};
        if (operation==="invoice") {
            payload.method=get("[data-method]").value.trim();
            payload.amount=Number(get("[data-amount]").value);
            if (!payload.method || !Number.isInteger(payload.amount) || payload.amount<1000 || payload.amount>1000000) {
                out.textContent="Isi metode dan nominal Rp1.000 sampai Rp1.000.000."; return;
            }
        }
        f.dataset.busy="1";
        select.disabled=true;
        try {
            if (operation==="invoice" && !await officeConfirm(`Buat tagihan sandbox ${payload.method} Rp${payload.amount.toLocaleString("id-ID")}? Tagihan uji sebelumnya tidak dipantau lagi.`)) return;
            if (box?.channels?.length && ["save","remove"].includes(operation) && !await officeConfirm("Ganti atau lepas akun sandbox? Tagihan uji sebelumnya tidak dipantau lagi.")) return;
            if (["test","save"].includes(operation)) payload.fields=Object.fromEntries(Array.from(f.querySelectorAll("[data-secret]"),x=>[x.dataset.secret,x.value]));
            payload.password=pass.value;
            pass.value="";
            out.textContent="Memeriksa sandbox…";
            const result=await api("/admin/api/connections",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
            if (!f.isConnected) return;
            if (result.sandbox) {
                boxes[provider]=result.sandbox;
                get("[data-body]").innerHTML=content(provider);
                if (result.qr?.startsWith("data:image/png;base64,") || /^https:\/\/(?:[a-z0-9-]+\.)*tripay\.co\.id\//i.test(result.qr)) {
                    const img=new Image();
                    img.src=result.qr; img.alt="QR uji pembayaran"; img.referrerPolicy="no-referrer"; img.className="img-fluid";
                    get("[data-body]").append(img);
                }
            }
            out.textContent=({save:"Akun uji tersimpan. ",remove:"Akun uji dilepas.",invoice:"Tagihan uji dibuat.",status:"Status uji diperbarui."}[operation]||"")+(result.message||"");
        } catch(err) {
            out.textContent=/<[^>]+>/.test(err.message)?"Server mengirim halaman error. Periksa koneksi dashboard.":err.message;
        } finally { delete f.dataset.busy; select.disabled=false; }
    });
})();
