(() => {
    const endpoint = "/admin/api/provider-media";
    const root = document.getElementById("media_container");
    if (!root) return;
    const get = selector => root.querySelector(selector);
    const escape = value => escapeHtml(String(value ?? ""));
    let items = [], online = false, busy = false, pending = new Set();
    const missing = v => !v.url || v.broken;
    const eligible = v => v.category === "Games" && !v.locked && v.active && missing(v);
    function label(v) {
        if(v.broken) return "Gambar rusak";
        if(!v.url) return "Sampul bawaan LIXAFA";
        if(v.source==="Manual")return "Unggahan admin" + (v.locked ? " · Terkunci" : "");
        return v.source + (v.locked ? " · Terkunci" : "");
    }
    function draw() {
        const query = get("#pm-q").value.toLowerCase().trim();
        const filter = get("#pm-filter").value;
        const list = items.filter(v => (v.name+" "+v.category).toLowerCase().includes(query) &&
            (!filter || filter==="empty" && missing(v) || filter==="lock" && v.locked ||
             filter==="review" && pending.has(v.id) || filter==="broken" && v.broken));
        get("#pm-stats").textContent = items.length+" provider · "+items.filter(missing).length+" tanpa gambar sumber";
        get("#pm-all").disabled = !items.some(eligible);
        get("#pm-grid").innerHTML = list.map(v=>{
            const src = !v.broken && /^(?:\/web\/|https:\/\/)/i.test(v.url) ? v.url : v.fallback;
            const own = v.source==="Manual" || ["IGDB","FreeToGame"].includes(v.source);
            return `<article data-id="${v.id}">
                <div class="pm-art">${src ? `<img src="${escape(src)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : '<i class="bi bi-image"></i>'}
                <span>${escape(v.category)}</span></div>
                <div class="pm-body"><h3>${escape(v.name)}</h3>
                <small>${v.count} produk · <span data-status>${escape(label(v))}</span></small>
                ${!v.url && v.free_missing ? "<p>Belum ada judul yang cocok di FreeToGame.</p>"
                    : pending.has(v.id) ? "<p>Belum ada hasil yang cocok persis.</p>" : ""}
                <div class="pm-actions">
                ${v.locked ? "" : `<button data-do="upload" class="pm-gold">Unggah</button>
                <input type="file" hidden accept="image/jpeg,image/png,image/webp">
                ${online && v.category==="Games" ? '<button data-do="find">Cari IGDB</button>' : ""}`}
                ${own ? `<button data-do="${v.locked?"unlock":"lock"}">${v.locked?"Buka kunci":"Kunci"}</button>` : ""}
                ${own && !v.locked ? '<button data-do="reset">Pulihkan</button>' : ""}
                </div><div data-picker></div></div></article>`;
        }).join("") || "<p>Tidak ada provider yang sesuai.</p>";
    }
    const note = msg => get("#pm-note").textContent = msg;
    async function refresh(){
        const data = await api(endpoint);
        items = data.items;
        online = data.igdb;
        get("#pm-help").innerHTML = 'Sampul game dicari otomatis lewat <a href="https://www.freetogame.com/" target="_blank" rel="noopener">FreeToGame</a>' +
            (online ? ' dan IGDB' : '') + '. Jika tidak cocok, desain LIXAFA tetap tampil. Satu sampul berlaku untuk semua nominal.';
        draw();
        if(batchRows.length)drawBatch();
    }
    async function run(job){
        if (busy) return;
        busy = root.inert = true;
        note("Memproses…");
        try { await job(); }
        catch(err){ note(err.message || "Gagal menyimpan. Muat ulang dan coba lagi."); }
        finally { busy = root.inert = false; }
    }
    function send(id,action,fields={}){
        const body=new FormData();
        body.set("action",action);
        Object.entries(fields).forEach(([k,v])=>body.set(k,v));
        return api(endpoint+"/"+id,{method:"POST",body});
    }
    async function update(id,action,fields){
        await send(id,action,fields);
        pending.delete(id);
        await refresh();
        note(action==="reset"?"Sampul bawaan dipulihkan.":"Perubahan tersimpan.");
    }
    let batchRows = [];
    const keyOf = value => value.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]+/gu,"");
    async function compact(file){
        if(!/^(image\/(jpeg|png|webp))$/i.test(file.type))throw Error("Pilih JPG, PNG atau WebP.");
        if(file.size>20*1024*1024)throw Error("File melebihi 20 MB.");
        const img = new Image();
        const url = URL.createObjectURL(file);
        try {
            img.src=url;
            await img.decode();
            const scale=Math.min(1,1280/Math.max(img.naturalWidth,img.naturalHeight));
            const canvas=document.createElement("canvas");
            canvas.width=Math.max(1,Math.round(img.naturalWidth*scale));
            canvas.height=Math.max(1,Math.round(img.naturalHeight*scale));
            canvas.getContext("2d").drawImage(img,0,0,canvas.width,canvas.height);
            const blob=await new Promise(resolve=>canvas.toBlob(resolve,"image/webp",0.91));
            canvas.width=canvas.height=1;
            if(!blob || blob.size>5242880)throw Error("Gambar gagal diperkecil.");
            return new File([blob],"cover."+(blob.type==="image/png"?"png":"webp"),{type:blob.type});
        } finally {
            URL.revokeObjectURL(url);
        }
    }
    function clearBatch(){
        for(const row of batchRows)if(row.preview)URL.revokeObjectURL(row.preview);
        batchRows=[];
        get("#pm-review").replaceChildren();
    }
    async function prepareBatch(files){
        clearBatch();
        for(const file of files){
            note("Menyiapkan gambar "+(batchRows.length+1)+" dari "+files.length+"…");
            const key=keyOf(file.name.replace(/\.[^.]+$/,""));
            const matches=items.filter(v=>key && [v.name,v.title,v.category+v.name].some(t=>t && keyOf(t)===key));
            const match=matches.length===1?matches[0]:null;
            const row={name:file.name,id:match?.id||"",reason:matches.length?"Pilih kategori":"Nama belum cocok"};
            try{
                row.file=await compact(file);
                row.preview=URL.createObjectURL(row.file);
            }catch(err){row.error=err.name==="Error"?err.message:"Gambar tidak terbaca.";}
            batchRows.push(row);
        }
        drawBatch();
        note("Periksa tujuan gambar. Sampul yang disimpan akan dikunci.");
    }
    function drawBatch(){
        const panel=get("#pm-review");
        if(!batchRows.length)return clearBatch();
        const counts=new Map();
        for(const r of batchRows)if(r.id && r.file)counts.set(r.id,(counts.get(r.id)||0)+1);
        const choices=items.map(v=>new Option(v.name+" · "+v.category+(v.locked?" (terkunci)":""),v.id));
        choices.forEach((o,i)=>o.disabled=items[i].locked);
        const html=batchRows.map((r,i)=>{
            const v=items.find(item=>item.id===r.id);
            const issue=r.error || (!v?r.reason:v.locked?"Terkunci":counts.get(r.id)>1?"Tujuan ganda, pilih salah satu":"");
            r.ready=!issue;
            return `<div class="pm-line">${r.preview?'<img src="'+r.preview+'" alt="">':'<span></span>'}
                <div>${escape(r.name)}<small>${escape(issue || (v.url?"Mengganti sampul lama":"Siap disimpan"))}</small></div>
                ${r.file?'<select aria-label="Tujuan gambar '+(i+1)+'" data-row="'+i+'"></select>':""}
                <button type="button" data-remove="${i}">Lewati</button></div>`;
        }).join("");
        const ready=batchRows.filter(r=>r.ready).length;
        panel.innerHTML=`<h3>Periksa sampul</h3><p>${ready} dari ${batchRows.length} siap. Gambar lain tidak akan dikirim.</p>
            <div class="pm-lines">${html}</div><div class="pm-actions">
            <button class="pm-gold" id="pm-save" ${ready?"":"disabled"}>Simpan ${ready} sampul</button><button id="pm-clear">Batal</button></div>`;
        for(const select of panel.querySelectorAll("select")){
            select.add(new Option("Pilih provider",""));
            for(const opt of choices)select.append(opt.cloneNode(true));
            select.value=batchRows[select.dataset.row].id;
        }
    }
    async function saveBatch(){
        const batch=batchRows.filter(r=>r.ready);
        let saved=0;
        for(const [i,row] of batch.entries()){
            note("Menyimpan "+(i+1)+" dari "+batch.length+"…");
            try{
                await send(row.id,"upload",{file:row.file});
                pending.delete(row.id);
                URL.revokeObjectURL(row.preview);
                batchRows.splice(batchRows.indexOf(row),1);
                saved++;
            }catch(err){
                row.error=err.message;
                if(!err.status || err.status===401)break;
            }
        }
        try{await refresh();}finally{drawBatch();}
        note(saved+" sampul tersimpan. "+batchRows.length+" belum tersimpan.");
    }
    root.addEventListener("error", e=>{
        const card=e.target.closest("article[data-id]");
        if(!card || e.target.tagName!=="IMG" || !e.target.closest(".pm-art"))return;
        const item=items.find(x=>x.id===card.dataset.id);
        if(!item)return;
        item.broken=true;
        if (item.fallback && e.target.getAttribute("src") !== item.fallback) e.target.src=item.fallback;
        else e.target.hidden=true;
        card.querySelector("[data-status]").textContent=label(item);
        get("#pm-stats").textContent=items.length+" provider · "+items.filter(missing).length+" tanpa gambar sumber";
    },true);
    root.addEventListener("change",e=>{
        if(e.target.id==="pm-filter")return draw();
        if(e.target.id==="pm-files"){
            const files=Array.from(e.target.files);
            e.target.value="";
            if(files.length)run(()=>prepareBatch(files));
            return;
        }
        if(e.target.hasAttribute("data-row")){
            const row=batchRows[e.target.dataset.row];
            row.id=e.target.value;
            row.error="";
            return drawBatch();
        }
        const file=e.target.files?.[0];
        if(!file)return;
        e.target.value="";

        const id=e.target.closest("article").dataset.id;
        run(async()=>update(id,"upload",{file:await compact(file)}));
    });
    root.addEventListener("input",e=>{if(e.target.id==="pm-q")draw();});
    root.addEventListener("click",async e=>{
        const btn=e.target.closest("button");
        if(!btn || busy)return;
        if(btn.id==="pm-bulk")return get("#pm-files").click();
        if(btn.id==="pm-clear"){clearBatch();return note("Pilihan dibatalkan.");}
        if(btn.hasAttribute("data-remove")){
            const [row]=batchRows.splice(Number(btn.dataset.remove),1);
            if(row.preview)URL.revokeObjectURL(row.preview);
            return drawBatch();
        }
        if(btn.id==="pm-save"){
            const replacing=batchRows.filter(r=>r.ready && items.find(v=>v.id===r.id)?.url).length;
            if(replacing && !await officeConfirm("Ganti "+replacing+" sampul lama dan simpan semua pilihan yang siap?"))return;
            return run(saveBatch);
        }
        if(btn.id==="pm-all")return run(async()=>{
            const batch=items.filter(eligible);
            let saved=0;
            let error="";
            for(const [i,v] of batch.entries()){
                note("Mencari "+(i+1)+" dari "+batch.length+" · "+v.name);
                let result;
                try { ({result}=await send(v.id,"auto")); }
                catch(err){error=err.message;break;}
                if(result==="review")pending.add(v.id);
                if(result==="saved"){saved++;pending.delete(v.id);}
            }
            await refresh();
            note(saved+" sampul tersimpan. "+pending.size+" tanpa kecocokan. "+error);
        });
        const card=btn.closest("article");
        if(!card)return;
        const id=card.dataset.id, action=btn.dataset.do;
        const picker=card.querySelector("[data-picker]");
        if(action==="upload")return card.querySelector("[type=file]").click();
        if(action==="reset" && !await officeConfirm("Kembali ke gambar produk atau gambar bawaan? Sistem dapat mengisi lagi sampul kosong."))return;
        if(action==="find"){
            picker.innerHTML='<input aria-label="Judul game" maxlength="100"><button data-do="search">Cari</button><div data-results></div>';
            const selected=items.find(v=>v.id===id);
            picker.querySelector("input").value=selected.title || selected.name;
            actionSearch();
            return;
        }
        function actionSearch(){
            const query=picker.querySelector("input").value;
            run(async()=>{
                const {options}=await send(id,"search",{query});
                picker.dataset.query=query;
                picker.querySelector("[data-results]").innerHTML=options.map(({name,code})=>
                    `<button data-do="pick" data-code="${escape(code)}"><img alt="" referrerpolicy="no-referrer" src="https://images.igdb.com/igdb/image/upload/t_cover_small/${escape(code)}.jpg">${escape(name)}</button>`
                ).join("") || "<p>Coba judul lain atau unggah sendiri.</p>";
                note("Pilih sampul untuk menyimpan dan mengunci.");
            });
        }
        if(action==="search")return actionSearch();
        run(()=>update(id,action,action==="pick"?{query:picker.dataset.query,code:btn.dataset.code}:{}));
    });
    window.loadProviderMedia=()=>{
        if(!ensurePermission("products:manage"))return;
        hideWorkspace();
        setActiveMenu("nav-media");
        byId("page-title").textContent="Media Provider";
        root.style.display="block";
        if(busy)return;
        if(batchRows.length)clearBatch();
        root.innerHTML=`<div class="pm-top"><div><strong id="pm-stats">Sampul provider</strong>
            <p id="pm-help"></p></div><button id="pm-all" class="pm-gold" disabled>Cari sampul game sekarang</button></div>
            <div class="pm-tools"><input type="search" aria-label="Cari provider" id="pm-q" placeholder="Cari game, operator atau kategori">
            <select id="pm-filter" aria-label="Filter sampul"><option value="">Semua gambar</option><option value="empty">Tanpa gambar sumber</option><option value="broken">Rusak</option><option value="review">Perlu dipilih</option><option value="lock">Terkunci</option></select></div>
            <div id="pm-note" role="status"></div>
            <details class="pm-import"><summary>Gunakan gambar sendiri</summary>
            <p>JPG, PNG atau WebP hingga 20 MB per gambar. Gunakan nama seperti free-fire.webp atau Games-Free-Fire.jpg. Pilih hanya gambar yang boleh digunakan di toko.</p>
            <button id="pm-bulk">Pilih beberapa gambar</button><input hidden id="pm-files" type="file" multiple accept="image/jpeg,image/png,image/webp">
            <div id="pm-review"></div></details><div id="pm-grid"></div>`;
        run(async()=>{await refresh();note("Gambar yang kamu pilih dikunci otomatis. Buka kunci untuk mengganti.");});
    };
})();
