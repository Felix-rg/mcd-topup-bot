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
        if(!v.url) return "Belum ada sampul";
        return v.source + (v.locked ? " · Terkunci" : "");
    }
    function draw() {
        const query = get("#pm-q").value.toLowerCase().trim();
        const filter = get("#pm-filter").value;
        const list = items.filter(v => (v.name+" "+v.category).toLowerCase().includes(query) &&
            (!filter || filter==="empty" && missing(v) || filter==="lock" && v.locked ||
             filter==="review" && pending.has(v.id) || filter==="broken" && v.broken));
        get("#pm-stats").textContent = items.length+" provider · "+items.filter(missing).length+" perlu gambar";
        get("#pm-all").disabled = !online || !items.some(eligible);
        get("#pm-grid").innerHTML = list.map(v=>{
            const src = !v.broken && /^(?:\/web\/|https:\/\/)/i.test(v.url) ? v.url : "";
            const own = v.source==="Manual" || v.source==="IGDB";
            return `<article data-id="${v.id}">
                <div class="pm-art">${src ? `<img src="${escape(src)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : '<i class="bi bi-image"></i>'}
                <span>${escape(v.category)}</span></div>
                <div class="pm-body"><h3>${escape(v.name)}</h3>
                <small>${v.count} produk · <span data-status>${escape(label(v))}</span></small>
                ${pending.has(v.id) ? "<p>Pilih sendiri, belum ada hasil yang cocok persis.</p>" : ""}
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
        get("#pm-help").textContent = online ?
            "IGDB aktif. Game baru tanpa gambar dicari otomatis. Hanya satu hasil dengan judul persis yang dipakai." :
            "IGDB belum aktif. Unggah satu gambar untuk semua nominal. Pilih JPG, PNG atau WebP hingga 5 MB.";
        draw();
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
    root.addEventListener("error", e=>{
        const card=e.target.closest("article[data-id]");
        if(!card || e.target.tagName!=="IMG" || !e.target.closest(".pm-art"))return;
        const item=items.find(x=>x.id===card.dataset.id);
        if(!item)return;
        item.broken=true;
        e.target.hidden=true;
        card.querySelector("[data-status]").textContent=label(item);
        get("#pm-stats").textContent=items.length+" provider · "+items.filter(missing).length+" perlu gambar";
    },true);
    root.addEventListener("change",e=>{
        if(e.target.id==="pm-filter")return draw();
        const file=e.target.files?.[0];
        if(!file)return;
        e.target.value="";
        if(file.size>5242880)return note("Gambar terlalu besar. Maksimal 5 MB.");
        const id=e.target.closest("article").dataset.id;
        run(()=>update(id,"upload",{file}));
    });
    root.addEventListener("input",e=>{if(e.target.id==="pm-q")draw();});
    root.addEventListener("click",async e=>{
        const btn=e.target.closest("button");
        if(!btn || busy)return;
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
            note(saved+" sampul tersimpan. "+pending.size+" perlu dipilih manual. "+error);
        });
        const card=btn.closest("article");
        if(!card)return;
        const id=card.dataset.id, action=btn.dataset.do;
        const picker=card.querySelector("[data-picker]");
        if(action==="upload")return card.querySelector("[type=file]").click();
        if(action==="reset" && !await officeConfirm("Kembali ke gambar produk atau gambar bawaan? IGDB dapat mengisi lagi sampul kosong."))return;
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
        root.innerHTML=`<div class="pm-top"><div><strong id="pm-stats">Sampul provider</strong>
            <p id="pm-help"></p></div><button id="pm-all" class="pm-gold" disabled>Isi sampul game kosong</button></div>
            <div class="pm-tools"><input type="search" aria-label="Cari provider" id="pm-q" placeholder="Cari game, operator atau kategori">
            <select id="pm-filter" aria-label="Filter sampul"><option value="">Semua gambar</option><option value="empty">Perlu gambar</option><option value="broken">Rusak</option><option value="review">Perlu dipilih</option><option value="lock">Terkunci</option></select></div>
            <div id="pm-note" role="status"></div><div id="pm-grid"></div>`;
        run(async()=>{await refresh();note("Gambar yang kamu pilih dikunci otomatis. Buka kunci untuk mengganti.");});
    };
})();
