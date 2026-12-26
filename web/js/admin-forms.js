// Build controls with DOM properties so provider and customer text stays inert.
window.officeForm = function(title, fields=[], submit="Simpan", help="") {
    return new Promise(resolve=>{
        const dialog=document.createElement("dialog");
        dialog.className="lf-office";
        dialog.innerHTML='<form><small>LIXAFA • ADMIN</small><h2 id="office-title"></h2><p></p><div class="office-fields"></div><footer><button type="button">Batal</button><button type="submit"></button></footer></form>';
        dialog.setAttribute("aria-label",title);
        const form=dialog.querySelector("form"), ok=form.querySelector('[type=submit]');
        form.querySelector("h2").textContent=title;
        form.querySelector("p").textContent=help;
        ok.textContent=submit;
        const cancel=form.querySelector('[type=button]');
        cancel.hidden=submit==="Tutup";
        cancel.onclick=()=>dialog.close();
        let answer=null, timer;
        for(const [name,label,type="text",value="",optional=false] of fields){
            const row=document.createElement("label");
            row.textContent=label+(optional?" (opsional)":"");
            const choices=typeof type==="object";
            const input=document.createElement(choices||["sku","product"].includes(type)?"select":"input");
            input.name=name;
            input.required=!optional;
            if(choices){
                input.add(new Option("Pilih…",""));
                for(const [id,text] of Object.entries(type)) input.add(new Option(text,id));
            }else if(["sku","product"].includes(type)){
                const search=document.createElement("input"), hint=document.createElement("small");
                search.type="search";
                search.placeholder="Cari nama, merek atau kode produk";
                search.setAttribute("aria-label",search.placeholder);
                search.onkeydown=e=>{if(e.key==="Enter")e.preventDefault();};
                row.append(search,hint);
                input.size=5;
                let version=0;
                search.oninput=()=>{
                    const current=++version;
                    clearTimeout(timer);
                    ok.disabled=true;
                    input.replaceChildren();
                    hint.textContent="Mencari…";
                    timer=setTimeout(async()=>{
                        try{
                            const data=await api("/admin/api/catalog/logical-products?limit=50&q="+encodeURIComponent(search.value.trim().slice(0,150)));
                            if(current!==version || !dialog.open)return;
                            for(const p of data.items)input.add(new Option([p.name,p.brand,p.category,/^lx-auto-/.test(p.sku)?"":p.sku].filter(Boolean).join(" • "),type==="sku"?p.sku:p.catalog_product_id));
                            input.selectedIndex=-1;
                            hint.textContent=input.length ? (input.length===50?"50 hasil pertama. Perjelas pencarian.":"Pilih produk dengan nominal dan varian yang sama."):"Tidak ditemukan. Coba kata lain atau buat draf.";
                        }catch{if(current===version)hint.textContent="Daftar gagal dimuat. Ketik ulang untuk mencoba lagi.";}
                    },240);
                };
                input.onchange=()=>{ok.disabled=!input.value;};
                search.value=value;
                search.oninput();
            }else{
                input.type=type;
                if(type==="number"){input.min=1;input.step=1;input.max=Number.MAX_SAFE_INTEGER;}
                else if(!optional)input.pattern=".*\\S.*";
            }
            if(!["sku","product"].includes(type))input.value=value??"";
            row.append(input);
            form.querySelector(".office-fields").append(row);
        }
        form.onsubmit=e=>{
            e.preventDefault();
            if(ok.disabled)return;
            answer=Object.fromEntries([...new FormData(form)].map(([k,v])=>[k,v.trim()]));
            dialog.close();
        };
        dialog.onclose=()=>{clearTimeout(timer);dialog.remove();resolve(answer);};
        dialog.addEventListener("focusin",event=>event.stopPropagation());
        document.body.append(dialog);
        dialog.showModal();
        (form.querySelector("input,select")|| (cancel.hidden?ok:cancel)).focus();
    });
};
window.officeConfirm=async message=>!!(await officeForm("Konfirmasi tindakan",[],"Lanjutkan",message));
window.officeInfo=message=>officeForm("Informasi",[],"Tutup",String(message));
