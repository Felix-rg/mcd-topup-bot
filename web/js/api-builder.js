// Samples stay in this browser. No credential values are read by the simulator.
window.apiBuilder = (() => {
  const examples = {
    fees:["Tarif pembayaran","/fees",{method:"QRIS",flat:750,percent:0.75}],
    invoice:["Buat tagihan","/invoices",{reference:"DEMO-1",url:"https://example.invalid/bayar"}],
    catalog:["Daftar produk","/products",{sku:"P10",name:"Pulsa 10.000",cost:9900}],
    balance:["Saldo pemasok","/balance",{balance:200000}],
    order:["Kirim pesanan","/orders",{reference:"DEMO-1",status:"PENDING"}],
    status:["Status pesanan","/status",{status:"SUCCESS"}]
  };
  const labels = {method:"Metode",flat:"Biaya tetap",percent:"Persentase",sku:"Kode SKU",name:"Nama produk",cost:"Modal",balance:"Saldo",reference:"Referensi",url:"URL tagihan",status:"Status"};
  const sample = {reference:"DEMO-1",amount:12000,sku:"P10",customer:"CONTOH",method:"QRIS",callback:"https://example.invalid/callback"};
  const esc = value => escapeHtml(String(value ?? ""));
  const opts = (items,value) => Object.entries(items).map(([key,label])=>
    `<option value="${esc(key)}" ${key===value?"selected":""}>${esc(label)}</option>`).join("");
  const param = (key="",source="reference") => `<div class="ab-pair" data-param>
    <input class="form-control" aria-label="Nama parameter API" value="${esc(key)}" placeholder="order_id">
    <select class="form-select" aria-label="Nilai dari LIXAFA">${opts({reference:"ID pesanan",amount:"Nominal",sku:"SKU",customer:"Tujuan",method:"Metode",callback:"Callback"},source)}</select>
    <button type="button" class="btn btn-outline-danger btn-sm" data-ab="remove">Hapus</button></div>`;
  const extra = (name="X-Merchant-ID",key="") => `<div class="ab-pair" data-extra>
    <label>Header API<input class="form-control" data-header value="${esc(name)}" placeholder="X-Merchant-ID"></label>
    <label>Kredensial<select class="form-select" data-extra-ref><option value="${esc(key)}">${esc(key||"Pilih kunci")}</option></select></label>
    <button type="button" class="btn btn-sm btn-outline-danger" data-ab="drop-header">Hapus</button></div>`;
  function editor(op, saved, base, sandbox) {
    const [title, path, fields] = examples[op];
    const readable = ["catalog","fees","balance"].includes(op);
    const array = ["fees","catalog"].includes(op);
    const text = JSON.stringify({data:array?[fields]:fields},null,2);
    const plan = saved || {method:readable?"GET":"POST",path,auth:"none",key:"",
      params:readable?{}:op==="invoice"?{order_id:"reference",amount:"amount"}:op==="order"?{sku:"sku",destination:"customer"}:{order_id:"reference"},
      mapping:Object.fromEntries(Object.keys(fields).map(k=>[k,"data."+(array?"0.":"")+k]))};
    return `<details data-destination="${saved?esc(base.replace(/\/+$/,"")+saved.path):""}" data-op="${op}">
      <summary>${title} · ${saved?"Tersimpan":"Contoh"}</summary>
      <label><input type="checkbox" data-include ${saved?"checked":""}> Simpan konfigurasi ini bersama profil</label>
      <h6>1 · Alamat dan akses</h6>
      <div class="ab-pair">
        <label>Metode<select class="form-select" data-method>${opts({GET:"GET",POST:"POST JSON"},plan.method)}</select></label>
        <label>Path<input class="form-control" data-path value="${esc(plan.path)}"></label>
      </div>
      <div class="ab-pair">
        <label>Autentikasi<select class="form-select" data-auth>${opts({none:"Tanpa kunci",bearer:"Bearer token","api-key":"X-API-Key"},plan.auth)}</select></label>
        <label ${plan.auth==="none"?"hidden":""}>Kolom kredensial<select class="form-select" data-keyref><option value="${esc(plan.key)}">${esc(plan.key||"Pilih kunci")}</option></select></label>
      </div>
      <div data-extra-list>${Object.entries(plan.headers||{}).map(([name,key])=>extra(name,key)).join("")}</div>
      <button class="btn btn-sm btn-outline-warning" type="button" data-ab="header">+ Header kredensial</button>
      <p class="mt-2 small">Contoh X-Merchant-ID atau X-Client-Key. Buat dulu kolom kredensial di profil, lalu pilih namanya di sini. Maksimal 6 header tambahan.</p>
      <h6>2 · Parameter request</h6>
      <div data-params>${Object.entries(plan.params).map(([k,v])=>param(k,v)).join("")}</div>
      <button class="btn btn-sm btn-outline-warning" type="button" data-ab="add">+ Parameter</button>
      <h6>3 · Pasangkan respons dengan LIXAFA</h6>
      <p>Tempel contoh JSON yang sudah disensor. Pilih jalur setiap nilai. Angka 0 berarti item pertama.</p>
      <textarea aria-label="Contoh respons JSON" spellcheck="false" class="form-control" rows="5" data-example>${esc(text)}</textarea>
      ${Object.entries(plan.mapping).map(([k,v])=>`<label class="ab-map">${labels[k]}<input class="form-control" data-output="${k}" value="${esc(v)}"><select class="form-select" data-choices aria-label="Pilih jalur ${labels[k]}"><option value="">Pilih jalur…</option></select></label>`).join("")}
      <button class="btn btn-warning btn-sm" type="button" data-ab="preview">Simulasikan</button>
      ${saved&&readable&&!sandbox?'<button type="button" class="btn btn-outline-warning btn-sm" data-ab="read">Tes GET tersimpan</button>':""}
      <pre aria-live="polite" hidden></pre>
    </details>`;
  }
  function render(kind,profile){
    const ops = kind==="payment"?["fees","invoice","status"]:["catalog","balance","order","status"];
    return `<div class="ab-box"><h5>Visual API Builder</h5>
      <p>Pilih fungsi yang dibutuhkan. Simulasi memakai data contoh di browser. Centang fungsi yang ingin disimpan, lalu simpan profil di bawah. Hilangkan centang untuk menghapus konfigurasi.</p>
      ${ops.map(op=>editor(op,profile?.plans?.[op],profile?.url,profile?.sandbox)).join("")}
      <small>Tes langsung memerlukan password owner dan URL baca yang diizinkan VPS. Hanya GET tanpa parameter untuk tarif, saldo atau katalog. Transaksi tetap simulasi.</small></div>`;
  }
  const get = (el,key)=>el.querySelector("[data-"+key+"]");
  function prepare(el){
    const keys = Array.from(el.closest("form").querySelectorAll("[data-key]"),i=>i.value.trim()).filter(Boolean);
    const ref = get(el,"keyref");
    ref.closest("label").hidden = get(el,"auth").value==="none";
    for(const select of el.querySelectorAll("[data-keyref],[data-extra-ref]")) {
      select.innerHTML=opts(Object.fromEntries([["","Pilih kunci"],...keys.map(k=>[k,k])]),select.value);
    }
    const values=Object.create(null);
    function walk(v,path,depth) {
      if(depth>12 || Object.keys(values).length>=150) return;
      if(v && typeof v==="object") {
        for(const [k,child] of Object.entries(v).slice(0,150)) {
          if(/^[\w-]+$/.test(k)) walk(child,path?path+"."+k:k,depth+1);
        }
      } else if(path) values[path]=path+" · "+String(v).slice(0,32);
    }
    try {walk(JSON.parse(get(el,"example").value),"",0);} catch {}
    el.querySelectorAll("[data-choices]").forEach(s=>s.innerHTML='<option value="">Pilih jalur…</option>'+opts(values,""));
  }
  function build(el){
    const params=Array.from(el.querySelectorAll("[data-param]"),r=>[r.querySelector("input").value.trim(),r.querySelector("select").value]);
    if(params.some(([k])=>!k)||new Set(params.map(([k])=>k)).size!==params.length) throw Error("Isi nama parameter yang berbeda.");
    const auth=get(el,"auth").value;
    const key=auth==="none"?"":get(el,"keyref").value;
    if(auth!=="none"&&!key) throw Error("Tambahkan kolom kredensial dan pilih kunci.");
    const headers=Array.from(el.querySelectorAll("[data-extra]"),r=>[get(r,"header").value.trim(),get(r,"extra-ref").value]);
    if(headers.some(([name,value])=>!name||!value)||new Set(headers.map(([k])=>k.toLowerCase())).size!==headers.length)
      throw Error("Isi nama header yang berbeda dan pilih kredensialnya.");
    return {method:get(el,"method").value,path:get(el,"path").value.trim(),auth,key,headers:Object.fromEntries(headers),params:Object.fromEntries(params),
      mapping:Object.fromEntries(Array.from(el.querySelectorAll("[data-output]"),i=>[i.dataset.output,i.value.trim()]))};
  }
  function collect(form){
    return Object.fromEntries(Array.from(form.querySelectorAll("[data-op]")).filter(el=>get(el,"include").checked).map(el=>[el.dataset.op,build(el)]));
  }
  function preview(el){
    const plan=build(el);
    let body;
    try {body=JSON.parse(get(el,"example").value);} catch {throw Error("Contoh respons belum berupa JSON valid.");}
    const values=Object.fromEntries(Object.entries(plan.params).map(([k,v])=>[k,sample[v]]));
    const mapped={};
    for(const [k,path] of Object.entries(plan.mapping)){
      let v=body;
      for(const key of path.split(".")) v=v!=null && Object.hasOwn(v,key)?v[key]:undefined;
      if(!["number","string"].includes(typeof v)) throw Error("Jalur "+labels[k]+" tidak cocok. Pilih ulang jalurnya.");
      mapped[labels[k]]=v;
    }
    const url=get(el.closest("form"),"url").value.replace(/\/+$/,"")||"https://example.invalid";
    const header = plan.auth==="none"?"":plan.auth==="bearer"?"Authorization: Bearer ••••":"X-API-Key: ••••";
    const query = plan.method==="GET" && Object.keys(values).length?"?"+new URLSearchParams(values):"";
    return ["Simulasi lokal",plan.method+" "+url+plan.path+query,header,...Object.keys(plan.headers).map(name=>name+": ••••"),plan.method==="POST"?JSON.stringify(values,null,2):"","Hasil pemetaan",JSON.stringify(mapped,null,2)].filter(Boolean).join("\n");
  }
  document.addEventListener("toggle",e=>{
    if(e.target.matches?.("[data-op]")&&e.target.open){
      for(const other of e.target.parentElement.querySelectorAll("[data-op][open]"))if(other!==e.target)other.open=false;
      prepare(e.target);
    }
  },true);
  document.addEventListener("input",e=>{
    const el=e.target.closest("[data-op]");
    if(el)el.querySelector("pre").hidden=true;
    if(el && e.target.matches("[data-example],[data-auth]")) prepare(el);
    if(e.target.matches("[data-key]")) e.target.form.querySelectorAll("[data-op][open]").forEach(prepare);
  });
  document.addEventListener("change",e=>{
    if(e.target.matches("[data-choices]")&&e.target.value)e.target.previousElementSibling.value=e.target.value;
  });
  document.addEventListener("click",async e=>{
    const action=e.target.dataset.ab;
    if(!action)return;
    const el=e.target.closest("[data-op]"), f=el.closest("form"), out=el.querySelector("pre");
    out.hidden=true;
    if(action==="header"){
      if(el.querySelectorAll("[data-extra]").length>=6){out.hidden=false;out.textContent="Maksimal 6 header tambahan.";return;}
      get(el,"extra-list").insertAdjacentHTML("beforeend",extra());prepare(el);return;
    }
    if(action==="drop-header")return e.target.closest("[data-extra]").remove();
    if(action==="add")return get(el,"params").insertAdjacentHTML("beforeend",param());
    if(action==="remove")return e.target.closest("[data-param]").remove();
    out.hidden=false;
    try{
      if(action==="preview"){out.textContent=preview(el);return;}
      const password=f.elements.password;
      if(!password.value)throw Error("Isi password owner di bawah, lalu ulangi tes.");
      if(!await officeConfirm("Kirim GET dengan konfigurasi dan kredensial tersimpan ke "+el.dataset.destination+"?"))return;
      const payload={action:"read_profile",id:f.dataset.id,operation:el.dataset.op,revision:Number(f.dataset.revision),password:password.value};
      password.value="";
      e.target.disabled=true;
      out.textContent="Membaca API…";
      const data=await api("/admin/api/connections",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
      out.textContent="Hasil GET tersimpan\n"+JSON.stringify(data.result,null,2);
    }catch(err){out.textContent=err.message;}finally{e.target.disabled=false;}
  });
  return {render,collect};
})();
