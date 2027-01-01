// Owner workspaces. All supplier and member text is untrusted.
(() => {
    const esc=s=>escapeHtml(String(s??""));
    const status={active:"Aktif",pending:"Menunggu",disabled:"Nonaktif"};
    const post=(path,body)=>api(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
    const when=v=>v?new Date(v.replace(" ","T").replace(/Z?$/,"Z")).toLocaleDateString("id-ID",{timeZone:"Asia/Jakarta",day:"numeric",month:"short",year:"numeric"}):"";
    const report=document.getElementById("business-report");
    if(report)report.ontoggle=async()=>{
        if(!report.open||report.hidden||currentAdmin?.role!=="owner")return;
        const out=report.querySelector("div");
        out.textContent="Menghitung laporan…";
        try{
            const v=await api("/admin/api/operations/analytics");
            if(report.hidden||!report.open)return;
            const metrics=[["Omzet",formatCurrency(v.revenue)],["Estimasi margin",v.margin===null?"Belum lengkap":formatCurrency(v.margin)],
                ["Member membeli",v.buyers],["Beli lebih dari sekali",v.repeat_buyers],
                ["Kembali dari periode lalu",v.retained+" / "+v.previous_buyers],
                ["Retensi",v.retention===null?"Belum ada pembanding":v.retention.toLocaleString("id-ID")+"%"]];
            out.innerHTML='<div class="lx-kpis">'+metrics.map(([k,n])=>'<div class="lx-metric">'+k+'<b>'+esc(n)+'</b></div>').join("")+'</div>'+
                '<p>'+esc(v.day)+' – '+esc(v.through)+' WIB · '+v.success+' sukses · '+v.refunds+' refund</p>'+
                '<small>Margin pesanan sukses setelah modal dan biaya merchant, sebelum biaya operasional. Retensi menghitung member yang membeli lagi dari 30 hari sebelumnya. Pesanan gratis tidak dihitung sebagai pembeli.</small>';
        }catch(err){out.textContent="Laporan gagal dimuat. Tutup dan buka lagi untuk mencoba.";}
    };
    let timer,refresh=0;
    window.loadOperations=async function(){
        clearTimeout(timer);
        const root=document.getElementById("ops-panel"), rev=++refresh;
        if(report){
            report.hidden=currentAdmin?.role!=="owner";
            if(report.hidden){report.open=false;report.querySelector("div").textContent="";}
        }
        if(!root || currentAdmin?.role!=="owner"){if(root)root.hidden=true;return;}
        root.hidden=false;
        const content=root.querySelector("div"),title=root.querySelector("summary");
        try{
            const data=await api("/admin/api/operations");
            if(rev!==refresh)return;
            const daily=data.daily, issues=data.health.filter(r=>r.ok===false).length;
            title.textContent=`Kondisi toko · ${data.count} pesanan perlu dicek · ${issues} peringatan`;
            const open=content.querySelector("details")?.open;
            content.innerHTML=`<div class="lx-flow"><small>${new Date(data.checked).toLocaleTimeString("id-ID",{timeZone:"Asia/Jakarta"})} WIB · Diperbarui tiap menit</small>
                <button type="button" data-refresh>Perbarui</button><button type="button" data-care>Antrean Care (${data.care})</button></div>
                <div class="lx-kpis">${data.health.map(row=>`<div class="lx-metric" data-ok="${row.ok}"><b>${esc(row.title)}</b><small>${esc(row.detail)}</small></div>`).join("")}</div>
                <details ${open?"open":""}><summary>Hari ini · ${daily.success} sukses dari ${daily.orders} pesanan</summary>
                <div class="lx-kpis">${[["Omzet",daily.revenue],["Modal",daily.cost],["Biaya merchant",daily.fees],["Potongan",daily.discounts],["Estimasi margin",daily.margin]].map(([name,n])=>`<div class="lx-metric">${name}<b>${n===null?"Belum lengkap":formatCurrency(n)}</b></div>`).join("")}</div>
                <small>Pesanan dibuat hari ini (WIB). Omzet sudah dipotong promo. Margin dari pesanan sukses sebelum biaya operasional. Biaya merchant memakai estimasi sampai dicocokkan.</small></details>
                ${data.count?`<h6>Prioritas penanganan</h6><small>Maksimal 50 pesanan. Waktu dihitung dari pembuatan pesanan. Cek status mengikuti jeda pemasok.</small>`:""}
                ${data.queue.map((r,i)=>`<article><div>${esc(r.label)}<small>${esc(r.id)} · ${esc(r.topup_status)}</small></div>
                <div class="lx-flow"><button data-detail="${i}">Detail</button>${r.has_chat?`<button data-thread="${i}">Chat pesanan</button>`:""}${r.checkable?`<button data-check="${i}">Cek status</button>`:""}</div></article>`).join("")}`;
            content.onclick=async e=>{
                const b=e.target.closest("button");
                if(!b)return;
                const d=b.dataset;
                if("refresh" in d)return loadOperations();
                if("care" in d)return loadCare({live:true});
                if("thread" in d)return loadCare({live:true,order:data.queue[d.thread].id});
                if("detail" in d)return showOrderDetail(data.queue[d.detail].id);
                if("check" in d){
                    b.disabled=true;
                    try{
                        await post("/admin/api/operations/"+encodeURIComponent(data.queue[d.check].id)+"/check",{});
                        await loadOperations();
                    }catch(err){showError(err,"Pemeriksaan gagal.");}
                    finally{b.disabled=false;}
                }
            };
        }catch(e){content.textContent="Pemantauan belum tersedia. Cek koneksi dan migrasi operasi.";}
        finally{
            if(rev===refresh)timer=setTimeout(function repeat(){
                if(rev!==refresh)return;
                if(document.hidden||!root.getClientRects().length||root.contains(document.activeElement)){timer=setTimeout(repeat,30000);return;}
                loadOperations();
            },60000);
        }
    };

    function setupOffer(form){
        const f=form.elements;
        form.dataset.key ||= crypto.randomUUID();
        form.oninput=()=>{
            const kind=f.kind.value;
            form.querySelector("[data-tier]").hidden=kind!=="tier";
            form.querySelector("[data-volume]").hidden=kind!=="volume";
            f.volume.disabled=kind!=="volume";
            f.volume.required=kind==="volume";
            f.minutes.max=kind==="flash"?1440:129600;
            const total=Number(f.amount.value)*Number(f.quantity.value);
            form.querySelector("output").textContent="Maksimal subsidi "+formatCurrency(total);
            f.budget.setCustomValidity(Number(f.budget.value)<total?"Anggaran harus mencakup seluruh kuota.":"");
        };
        form.oninput();
        form.onsubmit=async e=>{
            e.preventDefault();
            if(form.inert)return;
            form.inert=true;
            const kind=f.kind.value;
            const body={kind,batch:form.dataset.key,sku:f.sku.value.trim(),
                threshold:kind==="tier"?Number(f.level.value):kind==="volume"?Number(f.volume.value):0};
            for(const key of ["amount","quantity","budget","minutes"])body[key]=Number(f[key].value);
            try{
                const note=f.kind.selectedOptions[0].text+" · "+body.sku+" · "+body.minutes+" menit · "+body.quantity+" × "+formatCurrency(body.amount);
                const answer=await officeForm("Aktifkan harga khusus",[["password","Kata sandi owner","password"]],"Aktifkan",note);
                if(!answer)return;
                await post("/admin/api/growth/offers",{...body,password:answer.password});
                form.reset();form.dataset.key=crypto.randomUUID();form.closest("details").open=false;
                await loadGrowth();
            }catch(err){showError(err,"Harga khusus gagal disimpan.");}
            finally{form.inert=false;}
        };
    }

    window.loadGrowth=async function(page=1){
        const root=document.getElementById("growth-panel");
        if(!root)return;
        root.hidden=currentAdmin?.role!=="owner";
        if(root.hidden)return;
        const list=root.querySelector("[data-results]"), form=root.querySelector("form");
        setupOffer(root.querySelector("[data-offer]"));
        form.dataset.key ||= crypto.randomUUID();
        form.oninput=()=>{
            const total=Number(form.elements.amount.value)*Number(form.elements.quantity.value);
            form.querySelector("output").textContent="Maksimal subsidi "+formatCurrency(total);
        };
        form.oninput();
        form.onsubmit=async e=>{
            e.preventDefault();
            if(form.inert)return;
            form.inert=true;
            const payload=Object.fromEntries(new FormData(form));
            for(const k of ["amount","goal","minimum","quantity","days","qualifying","budget"])payload[k]=Number(payload[k]);
            payload.batch=form.dataset.key;
            try{
                const ans=await officeForm("Terbitkan program",[["password","Kata sandi owner","password"]],"Terbitkan",
                    payload.title+" · "+payload.quantity+" voucher · Batas subsidi "+formatCurrency(payload.quantity*payload.amount));
                if(!ans)return;
                await post("/admin/api/growth/program",{...payload,password:ans.password});
                form.reset();form.dataset.key=crypto.randomUUID(); form.closest("details").open=false;
                await loadGrowth();
            }catch(err){showError(err,"Program belum tersimpan.");}
            finally{form.inert=false;}
        };
        try{
            const data=await api("/admin/api/growth?page="+page);
            list.innerHTML=`<h6>Harga khusus</h6>${(data.offers||[]).map((o,i)=>`<article>
                <div><b>${esc(o.title)}</b> · ${esc(o.sku)}<small>Potongan ${formatCurrency(o.amount)} · ${o.used}/${o.quantity} terpakai atau dipesan</small>
                <small>${o.running?"Sampai "+new Date(o.ends_at.replace(" ","T").replace(/Z?$/,"Z")).toLocaleString("id-ID",{timeZone:"Asia/Jakarta"})+" WIB":"Selesai"}</small></div>
                ${o.running?`<button data-stop-offer="${i}">Hentikan</button>`:""}</article>`).join("")||"<small>Belum ada harga khusus.</small>"}
                <h6>Program loyalitas</h6>${data.programs.map((r,i)=>`<article>
                <div><b>${esc(r.title)}</b> · ${r.audience==="partner"?"Mitra":r.audience==="referral"?"Undang teman":"Semua member"}
                <small>${r.goal} ${r.audience==="referral"?"teman belanja":"transaksi"} mulai ${formatCurrency(r.qualifying)} · Potongan ${formatCurrency(r.amount)} dengan min. ${formatCurrency(r.minimum)}</small>
                <small>${r.claimed}/${r.quantity} diklaim · ${r.stopped_at?"Dihentikan":"Sampai "+when(r.expires_at)}</small></div>
                ${!r.stopped_at&&Date.parse(r.expires_at.replace(" ","T").replace(/Z?$/,"Z"))>Date.now()?`<button data-stop="${i}">Hentikan</button>`:""}</article>`).join("")||"<small>Belum ada program.</small>"}
                <h6>Reseller · Halaman ${page}</h6>${data.partners.map((r,i)=>`<article>
                    <div><b>${esc(r.shop)}</b><small>#${r.customer_id} · ${esc(r.name)} · ${status[r.status]} · ${r.sales} penjualan</small></div>
                    <div class="lx-flow">${r.status!=="active"?`<button data-id="${i}" data-choice="active">Aktifkan</button>`:""}
                    ${r.status!=="disabled"?`<button data-id="${i}" data-choice="disabled">${r.status==="pending"?"Tolak":"Nonaktifkan"}</button>`:""}</div></article>`).join("")||"<small>Belum ada pengajuan.</small>"}
                <div class="lx-flow">${page>1?'<button data-page="-1">Sebelumnya</button>':""}${data.more?'<button data-page="1">Berikutnya</button>':""}</div>`;
            list.onclick=async e=>{
                const b=e.target.closest("button"); if(!b)return;
                const d=b.dataset;
                if(d.page)return loadGrowth(page+Number(d.page));
                try{
                    if("stopOffer" in d){
                        if(!await officeConfirm("Hentikan harga khusus untuk pesanan baru?"))return;
                        await post("/admin/api/growth/offers/"+data.offers[d.stopOffer].id+"/stop",{});
                    }else if("stop" in d){
                        if(!await officeConfirm("Tutup klaim baru? Voucher yang sudah diklaim tetap berlaku sampai kedaluwarsa."))return;
                        await post("/admin/api/rewards/"+encodeURIComponent(data.programs[d.stop].id)+"/stop",{});
                    }else{
                        const r=data.partners[d.id];
                        if(!await officeConfirm(b.textContent+" mitra "+r.shop+" untuk akun #"+r.customer_id+"?"))return;
                        await post("/admin/api/growth/partner/"+r.customer_id,{status:d.choice,previous:r.status});
                    }
                    await loadGrowth(page);
                }catch(err){showError(err,"Perubahan gagal.");}
            };
        }catch(e){list.textContent="Daftar gagal dimuat. Buka kembali menu Promo.";}
    };
})();
