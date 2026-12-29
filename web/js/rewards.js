// The owner sees printable codes once. History and normal promotion exports omit them.
window.loadRewards = async function(root, owner) {
    root.hidden = !owner;
    if (!owner) { root.replaceChildren(); return; }
    const path = "/admin/api/rewards";
    const money = value=>"Rp"+Number(value).toLocaleString("id-ID");
    const date = value=>new Date(value.replace(" ","T").replace(/Z?$/,"Z")).toLocaleDateString("id-ID",{
        day:"numeric",month:"short",year:"numeric",hour:"2-digit",minute:"2-digit",timeZone:"Asia/Jakarta"
    })+" WIB";
    if (!root.querySelector("form")) root.innerHTML = `
        <summary>Kode hadiah <small>Saldo LIXAFA atau potongan belanja</small></summary>
        <form autocomplete="off">
          <div class="gift-fields">
            <label>Nama program<input name="title" required minlength="2" maxlength="70" placeholder="Angkringan · Belanja Rp20.000"></label>
            <label>Jenis hadiah<select name="kind"><option value="discount">Potongan sekali pakai</option><option value="wallet">Saldo LIXAFA</option></select></label>
            <label>Nilai per kode (Rp)<input name="amount" type="number" required value="2000" min="1" max="1000000"></label>
            <label>Jumlah kode<input name="quantity" type="number" required value="10" min="1" max="500"></label>
            <label>Batas anggaran (Rp)<input name="budget" type="number" required min="1" max="100000000" value="20000"></label>
            <label>Berlaku (hari)<input name="days" type="number" required min="1" max="365" value="30"></label>
            <label>Min. belanja di LIXAFA (Rp)<input name="minimum" type="number" required min="0" max="100000000" value="10000"></label>
            <label>Khusus akun (opsional)<input name="phone" type="tel" maxlength="17" placeholder="Nomor HP terdaftar"></label>
          </div>
          <p data-total aria-live="polite"></p>
          <small>Satu kode untuk satu klaim. Tanpa nomor tujuan, siapa pun yang punya kode bisa menukarnya. Untuk promo offline, kasir memeriksa struk sebelum membagikan kode.</small>
          <div class="gift-fields">
            <label>Konfirmasi kata sandi owner<input type="password" required name="password" autocomplete="current-password"></label>
            <button type="submit" class="btn btn-warning">Buat kode hadiah</button>
          </div>
        </form>
        <div data-print hidden>
          <strong>Kode hanya ditampilkan sekali. Simpan sebelum meninggalkan halaman.</strong>
          <textarea rows="5" class="form-control my-2" readonly aria-label="Kode siap dibagikan"></textarea>
          <button type="button" class="btn btn-warning" data-download>Unduh CSV</button>
          <button type="button" class="btn btn-outline-light" data-clear>Selesai dan sembunyikan</button>
        </div>
        <p role="status"></p><strong>100 program terbaru</strong><div data-history></div>`;
    const form=root.querySelector("form"), f=form.elements, message=root.querySelector("[role=status]");
    const printed=root.querySelector("[data-print]"), list=root.querySelector("[data-history]");
    const render=()=>{
        const total=f.amount.valueAsNumber*f.quantity.valueAsNumber;
        const wallet=f.kind.value==="wallet";
        f.minimum.disabled=wallet;
        f.minimum.parentElement.hidden=wallet;
        const over=total>f.budget.valueAsNumber;
        root.querySelector("[data-total]").textContent=Number.isFinite(total)?
            "Biaya maksimum "+money(total)+" · "+(over?"Melebihi anggaran":wallet?"Masuk ke saldo saat ditukar":"Terpakai saat checkout"):"Lengkapi nilai dan jumlah kode.";
        form.querySelector("button").disabled=over || !printed.hidden;
    };
    form.oninput=render;
    render();
    const history=async()=>{
        const rows=await api(path);
        list.innerHTML=rows.map(b=>`<article>
            <span><b>${escapeHtml(b.title)}</b> · ${b.kind==="wallet"?"Saldo":"Potongan"} ${money(b.amount)}
            <small>${b.claimed} dari ${b.quantity} diklaim · Maks. ${money(b.amount*b.quantity)} · ${b.target_id?"Khusus akun":"Umum"}</small>
            <small>Sampai ${date(b.expires_at)}</small></span>
            ${b.stopped_at?"Dihentikan":b.expired?"Berakhir":b.claimed===b.quantity?"Habis":`<button class="btn btn-sm btn-outline-danger" data-stop="${escapeHtml(b.id)}">Hentikan</button>`}
        </article>`).join("") || "<small>Belum ada kode yang dibuat.</small>";
    };
    const post=(url,body)=>api(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
    list.onclick=async e=>{
        const id=e.target.closest("[data-stop]")?.dataset.stop;
        if(!id || !await officeConfirm("Hentikan semua kode yang belum ditukar dalam program ini? Hadiah yang sudah diklaim tetap berlaku.")) return;
        try {await post(path+"/"+id+"/stop",{}); await history();} catch(err){message.textContent=err.message;}
    };
    form.onsubmit=async e=>{
        e.preventDefault();
        if(form.inert || !printed.hidden) return;
        const payload=Object.fromEntries(new FormData(form));
        for (const k of ["amount","quantity","budget","days","minimum"]) payload[k]=Number(payload[k]||0);
        form.inert=true;
        try {
            if(!await officeConfirm("Terbitkan "+payload.quantity+" kode hadiah asli dengan biaya maksimum "+money(payload.amount*payload.quantity)+"?"))return;
            payload.batch=form.dataset.batch ||= crypto.randomUUID();
            const result=await post(path,payload);
            delete form.dataset.batch;
            const area=printed.querySelector("textarea");
            area.value=result.codes.join("\n");
            printed.hidden=false;
            message.textContent="Berlaku sampai "+date(result.expires)+".";
            printed.querySelector("[data-download]").onclick=()=>{
                const csv=["Kode,Jenis,Nilai,Minimum,Batas_UTC",...result.codes.map(c=>
                    [c,payload.kind,payload.amount,payload.minimum,result.expires].join(","))].join("\r\n");
                const link=document.createElement("a");
                link.href=URL.createObjectURL(new Blob([csv],{type:"text/csv;charset=utf-8"}));
                link.download="LIXAFA-"+payload.batch+".csv";link.click();
                setTimeout(()=>URL.revokeObjectURL(link.href),5000);
            };
            printed.querySelector("[data-clear]").onclick=()=>{
                area.value=""; printed.hidden=true;
                printed.querySelector("[data-download]").onclick=null;
                printed.querySelector("[data-clear]").onclick=null;
                message.textContent="";render();
            };
            area.focus();
            await history();
        } catch(err){message.textContent=err.message;await history().catch(()=>{});}
        finally{payload.password=""; f.password.value="";form.inert=false;render();}
    };
    await history().catch(e=>message.textContent=e.message);
};
