// The existing admin client supplies authentication and HTML escaping.
window.financeLab = function (root, owner, openPricing=false) {
  const endpoint = "/admin/api/finance/";
  const fmt = (n) => (n == null ? "—" : Number(n).toLocaleString("id-ID"));
  const rp = (n) => (n == null ? "—" : "Rp" + fmt(n));
  const esc = (v) => escapeHtml(String(v ?? ""));
  const splits = [
    "Modal usaha",
    "Pengembangan",
    "Pemasaran",
    "Cadangan",
    "Pemilik",
  ];
  const table = (titles, rows) =>
    '<div class="table-responsive"><table class="table table-sm align-middle"><thead><tr>' +
    titles.map((t) => "<th>" + esc(t) + "</th>").join("") +
    "</tr></thead><tbody>" +
    rows
      .map(
        (row) =>
          "<tr>" + row.map((t,i) => "<td>" + (["SKU","ID"].includes(titles[i]) && String(t).length>16 ? "<details><summary>Lihat kode</summary>"+esc(t)+"</details>" : esc(t)) + "</td>").join("") + "</tr>",
      )
      .join("") +
    "</tbody></table></div>" +
    (rows.length ? "" : "<p>Belum ada data.</p>");
  const field = (name, label, value = 0, type = "number") =>
    `<label class="col-sm-4">${esc(label)}<input class="form-control" name="${name}" type="${type}" value="${esc(value)}" ${type === "number" ? 'min="0" step="1"' : ""}></label>`;
  const check = (name, label, v) =>
    `<label class="d-block"><input type="checkbox" name="${name}" ${v ? "checked" : ""}> ${esc(label)}</label>`;
  const btn = (title) =>
    `<button class="btn btn-warning my-2" type="submit">${title}</button>`;
  const section = (title, html) =>
    `<details class="border-bottom py-3"><summary class="fw-bold">${title}</summary><div class="pt-3">${html}</div></details>`;
  const form = (id, html, action) =>
    `<form id="lf-${id}"><div class="row g-2">${html}</div>${btn(action)}</form>`;
  const percent = (key, title, value = 0) =>
    `<label class="col-sm-4">${title} (%)<input class="form-control" name="${key}" inputmode="decimal" required value="${String(value / 100).replace(".", ",")}"></label>`;
  function basis(input) {
    const value = input.value.trim().replace(",", ".");
    const limit = input.name === "bps" ? 90 : 50;
    if (!/^\d+([.]\d{1,2})?$/.test(value) || Number(value) > limit) {
      input.focus();
      throw new Error("Isi persentase 0–" + limit + " dengan maksimal dua desimal, misalnya 0,75.");
    }
    return Math.round(Number(value) * 100);
  }
  const rateLabel = r => !r ? "Belum diketahui" :
    [r.flat && rp(r.flat), r.bps && fmt(r.bps / 100) + "%"].filter(Boolean).join(" + ") || "Rp0";
  const row = (kind, v, locked = false) => {
    if (["categories","products"].includes(kind))
      return `<div data-row="${kind}" class="row g-2">${field("key", kind === "categories" ? "Kategori (mis. Pulsa)" : "Kode SKU", v.key, "text")}
      ${ruleFields(v.rule)}<div><button type="button" data-delete class="btn btn-outline-danger btn-sm">Hapus aturan</button></div></div>`;
    const exp = kind === "expenses";
    return `<div class="row g-2 mb-1" data-row="${kind}">${locked
              ? '<div class="col-sm-4"><strong>Cadangan Tripay</strong><input type="hidden" name="name" value="Tripay"><small class="d-block">Wajib ada. Bukan prioritas pembayaran.</small></div>'
              : field("name", exp ? "Nama biaya" : "Nama tarif", v.name, "text")}
            ${field("amount", exp ? "Nominal (Rp)" : "Biaya tetap (Rp)", exp ? v.amount : v.flat)}
            ${
              exp
                ? `<label class="col-sm-4">Periode<select class="form-select" name="period">${[
                    ["month", "Bulanan"],
                    ["year", "Tahunan"],
                    ["once", "Bulan ini"],
                  ]
                    .map(
                      ([k, l]) =>
                        `<option value="${k}" ${k === v.period ? "selected" : ""}>${l}</option>`,
                    )
                    .join("")}</select></label>`
                : percent("bps", "Tarif", v.bps)
            }
            ${exp ? "" : `<div data-zero hidden>${check("confirmed_zero","Saya pastikan biaya toko Rp0",v.confirmed_zero)}</div>`}
            ${exp || locked ? "" : check("available", "Gunakan tarif ini", v.available)}
            ${locked ? '<input type="checkbox" name="available" checked hidden>' : '<div><button type="button" data-delete class="btn btn-sm btn-outline-danger">Hapus baris</button></div>'}</div>`;
  };
  function trend(data) {
    const max = Math.max(1, ...Object.values(data).map(Math.abs));
    return Object.entries(data)
      .sort()
      .map(
        ([day, v]) =>
          `<div class="d-flex align-items-center gap-2"><small>${esc(day)}</small><div class="flex-grow-1"><div class="${v < 0 ? "bg-danger" : "bg-success"}" style="height:10px;width:${(100 * Math.abs(v)) / max}%"></div></div><span>${rp(v)}</span></div>`,
      )
      .join("");
  }
  const ruleFields = r => `            <label>Strategi<select name="mode" class="form-select">${Object.entries(
              {
                balanced: "Seimbang",
                competitive: "Laba minimum",
                profit: "Target +20%",
                manual: "Manual",
              },
            )
              .map(
                ([k, v]) =>
                  `<option value="${k}" ${r.mode === k ? "selected" : ""}>${v}</option>`,
              )
              .join("")}</select></label>
            ${Object.entries({
              minimum: "Laba minimum",
              target: "Target laba",
              target_bps: "Target margin",
              step: "Pembulatan",
              reserve: "Cadangan",
              manual: "Harga manual",
            })
              .map(([k, v]) => k === "target_bps" ? percent(k, v, r[k]) : field(k, v + " (Rp)", r[k]))
              .join("")}
`;
  function setup(p) {
    const group = (kind, title, items) => `
      <div data-rows="${kind}">${items.map((v,i) => row(kind,v,kind === "rates" && !i)).join("")}</div>
      <div><button type="button" class="btn btn-outline-warning btn-sm" data-add="${kind}">+ ${title}</button></div>`;
    return form("config", `
      <fieldset><legend>1 · Biaya toko</legend>
      <p>Masukkan tagihan sesuai periode aslinya. Contoh, VPS bulanan dan domain tahunan. Kosongkan daftar jika belum ada biaya.</p>
      ${group("expenses","Tambah biaya",p.expenses)}
      ${field("volume","Perkiraan pesanan sukses per bulan",p.volume)}
      ${check("history","Gunakan jumlah bulan lalu jika tersedia",p.history)}
      <output id="lf-cost"></output></fieldset>
      <fieldset><legend>2 · Biaya pembayaran</legend>
      <p>Di Tripay, pilih siapa yang membayar biaya. Di sini, hanya bagian toko yang masuk ke hitungan harga jual.</p>
      <label>Tarif untuk usulan harga<select name="pricing_rate" required class="form-select">${p.rates.filter(r => r.available).map(r => `<option ${r.name === p.pricing_rate ? "selected" : ""}>${esc(r.name)}</option>`).join("")}</select></label>
      <output data-rate-summary aria-live="polite"></output>
      <div class="lf-bar"><button type="button" class="btn btn-warning" data-import>Ambil tarif Tripay</button>
      <button type="button" class="btn btn-outline-secondary" data-connect>API & pemasok</button></div>
      <div data-offers aria-live="polite" class="my-2"></div>
      <p>Saat checkout, biaya dari penyedia diutamakan. Jika biaya toko tidak terbaca, sistem mencari tarif metode lalu cadangan Tripay. Saat proteksi aktif, estimasi Rp0 saja tidak cukup untuk melanjutkan checkout.</p>
      <details data-edit-rates><summary>Atur cadangan dan tarif manual</summary>
      <small>Jika semua biaya dibayar pelanggan, isi kedua kolom dengan 0 lalu konfirmasi. Penyedia selain Tripay hanya untuk simulasi harga.</small>
      ${group("rates","Tambah tarif manual / pembanding",p.rates)}
      </details>
      </fieldset><fieldset><legend>3 · Harga jual</legend>
      <p>Atur laba per produk. Pembulatan Rp100 membuat harga naik ke kelipatan 100 berikutnya jika perlu.</p>
      <div class="row g-2" data-general>${ruleFields(p.rule)}</div>
      <details><summary>Aturan khusus per kategori dan SKU (${Object.keys(p.categories).length + Object.keys(p.products).length})</summary>
      <p>Aturan SKU menggantikan aturan kategori. Aturan kategori menggantikan aturan umum. Baris baru menyalin angka saat ini.</p>
      ${group("categories","Tambah kategori",Object.entries(p.categories).map(([key,rule])=>({key,rule})))}
      ${group("products","Pilih produk",Object.entries(p.products).map(([key,rule])=>({key,rule})))}</details></fieldset>
      <fieldset><legend>4 · Pembagian laba</legend>
      <div class="row g-2">            ${splits.map((s, i) => field("share" + i, s + " (%)", p.allocation[i])).join("")}
</div><output id="lf-total"></output></fieldset>
      <fieldset><legend>5 · Diskon dan penerapan</legend>
                  <label class="col-sm-6">Kategori harga otomatis<select name="scope" class="form-select">
              <option value="">Semua kategori Digiflazz</option>
              ${["Games","Pulsa","Data"].map(c => `<option ${p.auto_categories.length === 1 && p.auto_categories[0] === c ? "selected" : ""}>${c}</option>`).join("")}
            </select></label>
            ${field("budget", "Batas diskon bulanan Rp (0 = tanpa batas)", p.budget)}
            ${field("max_change", "Batas perubahan harga (%)", p.max_change)}
            ${check("guard", "Periksa batas laba dan anggaran saat checkout", p.guard)}
            ${check("subsidy", "Izinkan diskon di bawah margin dengan anggaran terbatas", p.subsidy)}
            ${check("publish", "Terapkan Smart Pricing saat pengambilan harga Digiflazz berikutnya", p.publish)}
            <p>Di luar kategori terpilih atau saat fitur mati, harga mengikuti aturan katalog biasa pada pengambilan berikutnya. Tagihan aktif tetap sama. Proteksi checkout berlaku segera setelah disimpan.</p>
            </fieldset><div id="lf-preview" role="status"></div>`,
      "Pratinjau sebelum simpan",
    );
  }
  const find = (s) => root.querySelector(s);
  const post = (action, body) =>
    api(endpoint + action, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  function readRule(container) {
    const values = {};
    for (const input of container.querySelectorAll("select,input")) {
      const k = input.name;
      if (k !== "key") values[k] = k === "mode" ? input.value :
        k === "target_bps" ? basis(input) : Number(input.value);
    }
    return values;
  }
  function updateGuide() {
    const f = find("#lf-config");
    if (!f) return;
    for (const input of f.querySelectorAll("input:not([type=checkbox])")) input.required = true;
    for (const mode of f.querySelectorAll('[name=mode]')) {
      const manual = mode.closest(".row").querySelector("[name=manual]");
      manual.closest("label").hidden = mode.value !== "manual";
      manual.min = mode.value === "manual" ? 1 : 0;
    }
    const fixed = Array.from(f.querySelectorAll('[data-row=expenses]')).reduce((sum,r) =>
      sum + Math.ceil(Number(r.querySelector("[name=amount]").value) /
        (r.querySelector("select").value === "year" ? 12 : 1)),0);
    const volume = Number(f.elements.volume.value);
    find("#lf-cost").textContent = rp(fixed) + " per bulan" + (volume ? " · " + rp(Math.ceil(fixed / volume)) + " per pesanan berdasarkan perkiraan" : "");
    const total = splits.reduce((sum,_,i)=>sum + Number(f.elements["share"+i].value),0);
    find("#lf-total").textContent = "Total " + total + "% · " + (total === 100 ? "Pas" : total < 100 ? "Kurang " + (100-total) + "%" : "Lebih " + (total-100) + "%");
  }
  const supported = name => /^Tripay(?::[A-Z0-9_-]{1,50})?$/.test(name);
  function refreshRates() {
    const pick = find('[name="pricing_rate"]');
    if (!pick) return;
    const previous = pick.value;
    const rows = Array.from(root.querySelectorAll('[data-row="rates"]'));
    const names = [];
    let summary = "Pilih tarif acuan.";
    for (const r of rows) {
      const name = r.querySelector("[name=name]").value.trim();
      const flat = r.querySelector("[name=amount]").value;
      const pct = r.querySelector("[name=bps]").value.trim().replace(",", ".");
      const zero = flat !== "" && Number(flat) === 0 && /^0+([.]0{1,2})?$/.test(pct);
      const verified = r.querySelector("[name=confirmed_zero]");
      r.querySelector("[data-zero]").hidden = !zero;
      if (!zero) verified.checked = false;
      if (!name || !r.querySelector("[name=available]").checked) continue;
      names.push(name);
      if (previous === name) {
        summary = zero && !verified.checked ? "Rp0 belum dikonfirmasi. Cek tarif di bawah sebelum menerapkan harga otomatis." :
          flat && /^\d+([.]\d{1,2})?$/.test(pct) ?
            "Biaya toko untuk usulan harga · " + rateLabel({flat:Number(flat),bps:Number(pct)*100}) :
            "Lengkapi kedua kolom tarif.";
      }
    }
    pick.replaceChildren(...names.map(name => new Option(name === "Tripay" ? "Tripay · cadangan" :
      supported(name) ? name : name + " · simulasi saja", name)));
    if (names.includes(previous)) pick.value = previous;
    else pick.selectedIndex = -1;
    find("[data-rate-summary]").textContent = summary;
  }
  async function showPricing(panel, policy) {
    try {
      const state=await api("/admin/api/catalog/auto?page=1");
      if(!panel.isConnected)return;
      const current=state.smart_categories||[];
      const rules=state.policy.rules;
      const next=c=>policy.publish&&(!policy.auto_categories.length||policy.auto_categories.includes(c));
      const label=smart=>smart?"Smart Pricing":"Markup lama";
      panel.innerHTML=`<h5>Harga Digiflazz</h5>
        ${table(["Kategori","Sekarang","Setelah ambil harga"],rules.map(r=>[r.category,label(current.includes(r.category)),label(next(r.category))]))}
        <p>Untuk memakai Finance di semua kategori, pilih Semua kategori Digiflazz di langkah 5, aktifkan proteksi dan Smart Pricing, lalu tinjau dan simpan. Berlaku saat daftar harga baru berhasil diambil.</p>
        <p>Produk manual memakai usulan Finance saat ditambahkan atau dihitung ulang. Harga lama tetap sampai kamu menyetujui perubahan.</p>
        <details><summary>Aturan lama dan batas kenaikan katalog</summary>
        <p>Markup lama hanya berlaku di luar Smart Pricing. Batas kenaikan katalog tetap melindungi semua kategori.</p>
        <form id="lf-legacy">
        ${rules.map(r=>`<fieldset class="my-2"><legend>${esc(r.category)}</legend><div class="row g-2">
          ${field(r.category+"-percent","Markup (%)",r.percent).replace('step="1"','step="any" max="500"')}
          ${field(r.category+"-minimum","Laba minimum (Rp)",r.minimum)}
          ${field(r.category+"-round_to","Pembulatan (Rp)",r.round_to)}
        </div></fieldset>`).join("")}
        ${field("max_increase","Batas kenaikan katalog (%)",state.policy.max_increase)}
        ${btn("Periksa perubahan aturan lama")}</form></details>`;
      const f=panel.querySelector("form");
      f.querySelectorAll("input").forEach(input=>{input.required=true;if(/minimum|round_to/.test(input.name))input.min=1;});
      f.onsubmit=async e=>{
        e.preventDefault();e.stopPropagation();
        const fields=new FormData(f), changes=[];
        const updated={...state.policy,rules:rules.map(r=>{
          const copy={...r};
          for(const k of ["percent","minimum","round_to"])copy[k]=Number(fields.get(r.category+"-"+k));
          if(JSON.stringify(r)!==JSON.stringify(copy))changes.push(r.category+" · "+copy.percent+"% · laba minimal "+rp(copy.minimum)+" · pembulatan "+rp(copy.round_to));
          return copy;
        }),max_increase:Number(fields.get("max_increase"))};
        if(updated.max_increase!==state.policy.max_increase)changes.push("Batas kenaikan "+updated.max_increase+"%");
        if(!changes.length)return officeInfo("Belum ada perubahan.");
        if(!await officeConfirm(changes.join("\n")+"\nHitung ulang katalog sekarang? Produk yang dijual bisa berubah atau disembunyikan. Perubahan di formulir lain belum disimpan."))return;
        f.inert=true;
        try{
          await api("/admin/api/catalog/auto/change",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action:"policy",revision:state.revision,policy:updated})});
          panel.textContent="Aturan tersimpan. Memuat ulang…";
          await showPricing(panel,policy);
        }catch(err){officeInfo(adminNotice(err.message,err.status));}finally{f.inert=false;}
      };
    }catch{panel.textContent="Status harga Digiflazz belum terbaca. Muat ulang laporan.";}
  }
  let request = 0, view=openPricing && owner ? "settings" : "home", dirty=false;
  const old=document.getElementById("lf-old");
  async function load(query = "") {
    const n = ++request;
    if(old)old.hidden=true;
    root.innerHTML = "<p>Memuat keuangan…</p>";
    try {
      const d = await api(endpoint + "overview?" + query);
      if (n !== request) return;
      const t = d.totals,
        params = new URLSearchParams(query),
        cur = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Jakarta" })
          .format(new Date())
          .slice(0, 7);
      const headers = [
        "Tanggal WIB",
        "ID",
        "SKU",
        "Penyedia",
        "Metode",
        "Status",
        "Harga neto",
        "Modal",
        "Biaya merchant",
        "Kontribusi",
        "Pencairan",
        "Revisi",
        "Estimasi",
      ];
      const ledger = d.ledger.map((x) => [
        x.day,
        x.id,
        x.sku,
        x.gateway,
        x.method,
        x.status,
        x.price,
        x.cost,
        x.fee,
        x.contribution,
        x.settlement,
        x.revision,
        x.estimate ? "Ya" : "Tidak",
      ]);
      const unsettled=d.ledger.filter(x=>x.settlement==="Belum cair");
      const canEdit=owner && cur===d.period;
      const menus={home:"Ringkasan",orders:"Transaksi",cash:"Pencairan",tools:"Simulasi",...(owner?{settings:"Atur harga & biaya"}:{})};
      const card=(label,value,hint)=>`<article><span>${label}</span><strong>${esc(value)}</strong><small>${esc(hint)}</small></article>`;
      const line=(label,value)=>`<div><span>${label}</span><b>${esc(value)}</b></div>`;
      const issues=[[t.open,"pesanan sudah dibayar, belum selesai"],[t.risk,"pesanan merugi"],[t.missing,"pesanan dengan biaya belum lengkap"],[t.estimated,"pesanan memakai estimasi biaya"]].filter(([count])=>count);
      root.innerHTML=`<div class="lf-bar">
          <nav aria-label="Menu keuangan">${Object.entries(menus).map(([key,title])=>`<button type="button" data-view="${key}">${title}</button>`).join("")}</nav>
          <form id="lf-month"><label>Bulan (WIB) <input required type="month" name="period" value="${esc(d.period)}"></label><button>Tampilkan</button></form>
        </div>
        <section data-pane="home">
          <div class="lf-metrics">
            ${card("Penjualan",rp(t.sales),"Setelah diskon")}
            ${card("Estimasi laba",rp(t.profit),t.margin==null?"Sebelum pajak":"Margin "+fmt(t.margin)+"% · sebelum pajak")}
            ${card("Pesanan sukses",fmt(t.success),"Dari "+fmt(t.attempts)+" pesanan")}
            ${card("Belum dicocokkan",rp(t.pending),"Penerimaan dari pembayaran eksternal")}
          </div>
          <div class="lf-columns"><article><h3>Perhitungan laba</h3>
            ${line("Penjualan bersih",rp(t.sales))}${line("Modal produk",rp(t.cost))}
            ${line("Biaya pembayaran",rp(t.fees))}${line("Biaya operasional",rp(t.fixed))}
            ${line("Laba sebelum pajak",rp(t.profit))}
          </article><article><h3>${issues.length?"Perlu diperiksa":"Status bulan ini"}</h3>
            ${issues.length?issues.map(([count,msg])=>`<p><b>${fmt(count)}</b> ${msg}</p>`).join(""):`<p>${t.attempts?"Tidak ada kendala yang tercatat.":"Belum ada pesanan bulan ini. Biaya operasional tetap dihitung."}</p>`}
            <button data-view="orders">Lihat transaksi</button> <button data-view="cash">Cek pencairan</button>
          </article></div>
          <details><summary>Target dan proyeksi</summary>
            ${line("Perkiraan akhir bulan",rp(t.projection))}${line("Titik impas",t.breakeven==null?"Belum cukup data":fmt(t.breakeven)+" pesanan")}
            ${line("Volume acuan",fmt(d.volume)+" pesanan")}${line("Operasional per pesanan",rp(d.overhead))}
          </details>
          <div id="lf-trend"></div>
        </section>
        <section data-pane="settings" hidden>
          ${canEdit?setup(d.policy)+'<section id="lf-pricing">Memuat harga Digiflazz…</section>':owner?'<p>Pengaturan hanya tersedia pada bulan berjalan.</p><button data-current>Buka bulan ini</button>':""}
        </section>
        <section data-pane="tools" hidden>
          <h3>Bandingkan harga dan biaya</h3><p>Simulasi ini tidak mengubah harga toko atau memindahkan uang.</p>
          ${form("filter", field("search","Nama atau kode produk",params.get("search")||"","text")+field("market","Harga pesaing (Rp)",params.get("market"))+field("sample","Contoh tagihan (Rp)",params.get("sample")||10000)+field("cash","Kas bebas (Rp)",params.get("cash")),'Hitung simulasi')}
          <div id="lf-tools"></div>
        </section>
        <section data-pane="cash" hidden>
                ${section(
                  "Kas dan pencairan",
                  table(
                    [
                      "Dana cocok",
                      "Belum dicocokkan",
                      "Penjualan internal",
                      "Refund produk",
                      "Diskon",
                    ],
                    [
                      [
                        t.received,
                        t.pending,
                        t.internal,
                        t.refunds,
                        t.discount,
                      ].map(rp),
                    ],
                  ) +
                    "<p>Menurut bulan pembuatan pesanan. Dana cocok adalah penerimaan sebelum arus keluar refund. Cocokkan satu referensi unik per pesanan. Saldo pemasok terakhir yang tercatat " +
                    esc(
                      d.balance
                        ? rp(d.balance[0]) + " (" + d.balance[1] + " UTC)"
                        : "belum tersedia",
                    ) +
                    "</p>" +
                    (owner && !unsettled.length ? "<p>Tidak ada pesanan yang perlu dicocokkan bulan ini.</p>" : owner
                      ? form(
                          "settle",
                          `<label class="col-12">Pilih pesanan<select name="order_id" required class="form-select">
                            <option value="">Tanggal · metode · tagihan · akhir nomor pesanan</option>
                            ${unsettled.map(x=>`<option value="${esc(x.id)}">${esc(x.day)} · ${esc(x.method)} · ${rp(x.price)} · …${esc(String(x.id).slice(-8))}</option>`).join("")}
                          </select></label><output class="col-12" data-payment></output>` +
                            field(
                              "bank_ref",
                              "Referensi bank unik",
                              "",
                              "text",
                            ) +
                            field("received", "Dana masuk") +
                            field("fee", "Biaya merchant"),
                          "Cocokkan penerimaan",
                        )
                      : ""),
                )}
        </section><section data-pane="orders" hidden>
                ${section("Buku transaksi dan ekspor", "<button type='button' class='btn btn-outline-secondary mb-2' data-csv>Unduh CSV</button> <button type='button' class='btn btn-outline-secondary mb-2' data-xlsx>Unduh Excel</button><p>100 terbaru. Ekspor memuat seluruh pesanan yang dibayar atau dikembalikan.</p>" + table(["Tanggal","Metode","Tagihan","Status","Pencairan","ID"],d.ledger.slice(0,100).map(x=>[
                    x.day,x.method,rp(x.price),({SUCCESS:"Berhasil",PROCESSING:"Diproses",FAILED:"Gagal",PENDING_PROVIDER:"Menunggu pemasok",Refund:"Dana dikembalikan"})[x.status]||x.status,x.settlement==="Belum cair"?"Belum dicocokkan":x.settlement,x.id])))}
        </section><div id="lf-extras" hidden>
                ${section(
                  "Simulasi biaya pembayaran",
                  table(
                    ["Tarif", "Biaya toko", "Penggunaan"],
                    d.simulation.map((r) => [
                      r.name,
                      rp(r.fee),
                      r.name === d.policy.pricing_rate ? "Acuan harga" : r.name === "Tripay" ? "Cadangan" : supported(r.name) ? "Per metode" : r.live ? "Terhubung" : "Simulasi",
                    ]),
                  ),
                )}
                ${section(
                  "Rekomendasi harga",
                  "<p>50 produk aktif pertama dari katalog saat ini. Gunakan pencarian untuk membandingkan satu SKU dengan harga pesaing.</p>" +
                    table(
                      [
                        "Produk",
                        "Modal",
                        "Sekarang",
                        "Usulan",
                        "Estimasi laba",
                        "Evaluasi",
                      ],
                      d.recommendations.map((r) => [
                        r.name,
                        rp(r.cost),
                        rp(r.current),
                        rp(r.price),
                        rp(r.profit),
                        !r.safe
                          ? "Tahan"
                          : r.above_market
                            ? "Di atas pasar"
                            : "Aman",
                      ]),
                    ),
                )}
                ${section(
                  "Tren dan performa",
                  "<p>Harga kandidat memakai kontribusi per pesanan tertinggi dari minimal dua harga dengan masing-masing 20 pesanan. Perubahan tetap manual.</p>" +
                    table(
                      ["SKU", "Sukses", "Pesanan", "Kontribusi", "Kandidat"],
                      d.insights.map((r) => [
                        r.sku,
                        r.success,
                        r.attempts,
                        rp(r.contribution),
                        rp(r.candidate),
                      ]),
                    ) +
                    "<h6>Kontribusi mingguan</h6>" +
                    trend(t.weekly) +
                    "<h6>Kontribusi harian</h6>" +
                    trend(d.daily),
                )}
                ${section("Usulan alokasi kas", "<p>Simulasi tanpa transfer. Masukkan kas bebas setelah pajak, kewajiban, dan modal kerja.</p>" + table(splits, [d.allocation.map(rp)]))}
                ${section(
                  "Riwayat terbaru",
                  table(
                    [
                      "Waktu UTC",
                      "SKU",
                      "Sebelum",
                      "Sesudah",
                      "Modal",
                      "Revisi",
                    ],
                    d.prices.map((r) => [
                      r.created_at,
                      r.sku,
                      rp(r.old_price),
                      rp(r.price),
                      rp(r.cost),
                      r.revision,
                    ]),
                  ) +
                    table(
                      ["Waktu UTC", "Admin", "Revisi"],
                      d.changes.map((r) => [r.created_at, r.actor, r.revision]),
                    ),
                )}

        </div>`;
      const settle=find("#lf-settle");
      if(settle){
        const pick=settle.elements.order_id;
        settle.elements.bank_ref.required=true;
        pick.onchange=()=>{
          const item=unsettled.find(x=>String(x.id)===pick.value);
          settle.elements.received.value="";
          settle.elements.fee.value="";
          settle.elements.received.required=settle.elements.fee.required=true;
          find("[data-payment]").textContent=item?"Nomor lengkap "+item.id+" · Tagihan "+rp(item.price)+" · Perkiraan masuk "+rp(item.net)+". Isi dana dan biaya sesuai bukti bank.":"";
        };
      }
      const [fees,prices,trendPanel,allocation,history]=root.querySelectorAll("#lf-extras > details");
      find("#lf-tools").append(prices,fees,allocation);
      find("#lf-trend").append(trendPanel);
      find('[data-pane="orders"]').append(history);
      find("#lf-extras").remove();
      for(const pane of ["orders","cash"])find('[data-pane="'+pane+'"] details').open=true;
      prices.open=true;
      function navigate(key){
        view=Object.hasOwn(menus,key)?key:"home";
        root.querySelectorAll("[data-pane]").forEach(el=>el.hidden=el.dataset.pane!==view);
        root.querySelectorAll("nav [data-view]").forEach(el=>el.setAttribute("aria-pressed",String(el.dataset.view===view)));
        if(old)old.hidden=view!=="orders";
      }
      navigate(view);
      const panel=find("#lf-pricing");
      let step=0;
      const config=find("#lf-config");
      if(panel){
        const advanced=document.createElement("details");
        advanced.innerHTML="<summary>Status harga Digiflazz dan aturan lama</summary>";
        panel.replaceWith(advanced);
        advanced.append(panel);
        void showPricing(panel,d.policy);
        const steps=[...config.querySelectorAll("fieldset")];
        const titles=["Operasional","Pembayaran","Harga jual","Pembagian laba","Penerapan"];
        config.insertAdjacentHTML("afterbegin",`<div class="lf-steps">${titles.map((title,i)=>`<button type="button" data-step="${i}">${i+1}. ${title}</button>`).join("")}</div>`);
        config.insertAdjacentHTML("beforeend",'<div class="lf-next"><button type="button" data-back>Kembali</button><button type="button" data-next>Lanjut</button></div>');
        function selectStep(i){
          step=i;
          steps.forEach((el,index)=>el.hidden=index!==i);
          config.querySelectorAll("[data-step]").forEach((el,index)=>el.setAttribute("aria-pressed",String(index===i)));
          find("[data-back]").hidden=i===0;
          find("[data-next]").hidden=i===steps.length-1;
          find('#lf-config [type="submit"]').hidden=i!==steps.length-1;
          find("#lf-preview").hidden=i!==steps.length-1;
        }
        config.addEventListener("click",e=>{
          if(e.target.hasAttribute("data-step"))selectStep(Number(e.target.dataset.step));
          if(e.target.hasAttribute("data-back"))selectStep(Math.max(0,step-1));
          if(e.target.hasAttribute("data-next")){
            const bad=steps[step].querySelector(":invalid");
            if(bad){bad.reportValidity();return;}
            selectStep(Math.min(steps.length-1,step+1));
          }
        });
        config.addEventListener("invalid",e=>{
          const bad=config.querySelector("input:invalid, select:invalid");
          if(bad===e.target){
            const index=steps.indexOf(bad.closest("fieldset"));
            if(index>=0)selectStep(index);
            const box=bad.closest("details");if(box)box.open=true;
          }
        },true);
        selectStep(0);
      }
      dirty=false;
      updateGuide();
      refreshRates();
      let offers = [];
      let approvedPreview = "", editVersion = 0, configDirty=false;
      function invalidate() {
        dirty=configDirty=true;
        editVersion++;
        approvedPreview = "";
        const panel = find("#lf-preview");
        if (panel) {
          panel.replaceChildren();
          find('#lf-config [type="submit"]').textContent = "Pratinjau sebelum simpan";
        }
      }
      root.oninput = e => {
        if(e.target.closest("#lf-settle, #lf-legacy"))dirty=true;
        if (!e.target.closest("#lf-config")) return;
        invalidate(); updateGuide();
        if (e.target.closest('[data-row="rates"]') || e.target.name === "pricing_rate") {
          if (e.target.name === "name") e.target.closest("[data-row]").querySelector("[name=confirmed_zero]").checked=false;
          refreshRates();
        }
      };
      root.onclick = async (e) => {
        const a = e.target.dataset;
        if(a.view){navigate(a.view);return;}
        if("current" in a)return load();
        if ("connect" in a) {
          if (await officeConfirm("Buka API & Pemasok? Perubahan yang belum disimpan akan hilang.")) window.loadApiMonitor();
          return;
        }
        if ("import" in a) {
          const panel = find("[data-offers]");
          panel.textContent = "Membaca biaya merchant…";
          e.target.disabled = true;
          try {
            const result = await api(endpoint + "tripay-rates");
            if (n !== request || !panel.isConnected) return;
            offers = result.rates;
            if (!offers.length) {
              panel.textContent = "Tidak ada metode aktif dengan rincian biaya toko lengkap. Tarif lama tetap.";
              return;
            }
            panel.innerHTML = `<p>Tarif dasar per metode. Tagihan akhir mengikuti nominal dan batas biaya Tripay.</p>
              <button type="button" class="btn btn-outline-warning" data-all-rates>Impor semua (${offers.length})</button>
              <p data-rate-note>Impor mengisi formulir saja. Pilih acuan harga secara terpisah.</p>
              <div class="lf-offers">${offers.map((r,i)=>`<div>
                <strong>${esc(r.name.slice(7))}</strong>
                <span>Toko <b>${esc(rateLabel(r))}</b></span>
                <span>Pelanggan <b>${esc(rateLabel(r.customer))}</b></span>
                <button type="button" class="btn btn-sm btn-outline-warning" data-offer="${i}" aria-label="Impor ${esc(r.name)}">Impor</button>
              </div>`).join("")}</div>`;
          } catch {
            panel.textContent = "Gagal membaca tarif. Periksa koneksi Tripay dan izin API. Tarif lama tetap.";
          } finally { e.target.disabled = false; }
          return;
        }
        if ("offer" in a || "allRates" in a) {
          const selected = "allRates" in a ? offers : [offers[Number(a.offer)]];
          const rows = [...root.querySelectorAll('[data-row="rates"]')];
          const existing = new Map(rows.map(r=>[r.querySelector("[name=name]").value.trim().toLowerCase(),r]));
          if (existing.size !== rows.length) return officeInfo("Perbaiki nama tarif yang sama sebelum impor.");
          const changes = selected.map(rate=>({rate,old:existing.get(rate.name.toLowerCase())}));
          const updates = changes.filter(c=>c.old).length;
          if (rows.length + changes.length - updates > 100) return officeInfo("Maksimal 100 tarif. Impor per metode atau hapus tarif lama.");
          const version = editVersion;
          if (updates && !await officeConfirm("Perbarui " + updates + " tarif yang sudah ada di formulir? Cadangan dan pilihan acuan harga tetap.")) return;
          if (version !== editVersion || !e.target.isConnected) return;
          for (const {rate,old} of changes) {
            const html = row("rates", {...rate,confirmed_zero:rate.flat===0 && rate.bps===0,
              available:old ? old.querySelector("[name=available]").checked : true});
            if (old) old.outerHTML = html;
            else find('[data-rows=rates]').insertAdjacentHTML("beforeend",html);
          }
          invalidate();
          updateGuide();
          refreshRates();
          find("[data-rate-note]").textContent = changes.length + " tarif masuk formulir. Acuan harga tetap. Tinjau dan simpan di langkah 5.";
          return;
        }
        if (a.add && ["categories","products"].includes(a.add)) {
          try { readRule(find("[data-general]")); } catch (err) { return officeInfo(err.message); }
        }
        let selectedKey="";
        if(a.add==="products"){
          const picked=await officeForm("Aturan harga produk",[["sku","Cari produk","sku"]],"Gunakan produk");
          if(!picked||!e.target.isConnected)return;
          selectedKey=picked.sku;
          if(Array.from(root.querySelectorAll('[data-row="products"] input[name=key]')).some(input=>input.value===selectedKey))
            return officeInfo("Produk ini sudah memiliki aturan. Edit aturan yang ada.");
        }
        if (a.add === "rates" && root.querySelectorAll('[data-row="rates"]').length >= 100) return officeInfo("Maksimal 100 tarif.");
        if (a.add)
          find('[data-rows="' + a.add + '"]').insertAdjacentHTML(
            "beforeend",
            row(a.add, ["categories","products"].includes(a.add)
              ? { key: selectedKey, rule: readRule(find("[data-general]")) }
              : { name: "", available: true, flat: 0, amount: 0 }),
          );
        if ("delete" in a) e.target.closest("[data-row]").remove();
        if (a.add || "delete" in a) { invalidate(); refreshRates(); updateGuide(); }
        if ("xlsx" in a) {
          try {
            const response = await fetch(
              endpoint + "export?period=" + encodeURIComponent(d.period),
            );
            if (!response.ok) throw new Error("Ekspor Excel gagal.");
            const link = document.createElement("a");
            link.href = URL.createObjectURL(await response.blob());
            link.download = "LIXAFA-" + d.period + ".xlsx";
            link.click();
            setTimeout(() => URL.revokeObjectURL(link.href), 1000);
          } catch (err) {
            officeInfo(err.message);
          }
        }
        if ("csv" in a) {
          const cell = (v) =>
            '"' +
            String(v ?? "")
              .replace(/^[\s]*[=+@-]/, (s) =>
                typeof v === "string" ? "'" + s : s,
              )
              .replaceAll('"', '""') +
            '"';
          const link = document.createElement("a");
          link.href = URL.createObjectURL(
            new Blob(
              [
                "\uFEFF" +
                  [headers, ...ledger]
                    .map((r) => r.map(cell).join(";"))
                    .join("\r\n"),
              ],
              { type: "text/csv" },
            ),
          );
          link.download = "LIXAFA-" + d.period + ".csv";
          link.click();
          setTimeout(() => URL.revokeObjectURL(link.href), 1000);
        }
      };
      root.onsubmit = async (e) => {
        e.preventDefault();
        const f = e.target,
          data = new FormData(f),
          val = (k) => Number(data.get(k));
        if(f.id==="lf-config" && step!==4){find("[data-next]").click();return;}
        if(dirty && f.id!=="lf-config" && f.id!=="lf-settle" && !await officeConfirm("Ada isian belum disimpan. Muat ulang dan buang perubahan?"))return;
        if(f.id==="lf-month")return load(new URLSearchParams(data).toString());
        if (f.id === "lf-filter") {
          data.set("period",d.period);
          const params = new URLSearchParams(data);
          for (const key of ["period", "cash", "market", "sample"]) {
            if (!params.get(key)) params.delete(key);
          }
          return load(params.toString());
        }
        const submit = f.querySelector('[type="submit"]');
        submit.disabled = true;
        try {
          if (f.id === "lf-settle") {
            if(configDirty && !await officeConfirm("Pengaturan harga belum disimpan. Lanjutkan pencocokan dan buang perubahan harga?"))return;
            if (
              !await officeConfirm(
                "Cocokkan "+rp(val("received"))+" untuk pesanan "+data.get("order_id")+" dengan referensi "+data.get("bank_ref")+"? Referensi hanya bisa dipakai sekali.",
              )
            )
              return;
            await post("settle", {
              ...Object.fromEntries(data),
              fee: val("fee"),
              received: val("received"),
            });
          } else {
            const p = JSON.parse(JSON.stringify(d.policy));
            p.pricing_rate = data.get("pricing_rate");
            if (!p.pricing_rate) throw new Error("Pilih tarif perencanaan yang aktif.");
            p.auto_categories = data.get("scope") ? [data.get("scope")] : [];
            for (const k of ["volume", "budget", "max_change"]) p[k] = val(k);
            for (const k of ["history", "guard", "publish", "subsidy"])
              p[k] = data.has(k);
            if (p.publish && !supported(p.pricing_rate)) throw new Error("Tarif pembanding hanya untuk simulasi. Pilih Tripay atau matikan penerapan harga otomatis.");
            p.rule = readRule(find("[data-general]"));
            for (const k of ["categories","products"]) {
              const entries = Array.from(f.querySelectorAll("[data-row="+k+"]"), r =>
                [r.querySelector("[name=key]").value.trim(),readRule(r)]);
              p[k] = Object.fromEntries(entries);
              if (entries.length !== Object.keys(p[k]).length) throw new Error("Ada kategori atau SKU yang sama dua kali.");
            }
            if (p.publish && !p.guard) throw new Error("Aktifkan pemeriksaan batas laba sebelum menerapkan harga otomatis.");
            if (p.subsidy && !p.budget) throw new Error("Isi batas diskon bulanan untuk subsidi.");
            p.allocation = splits.map((_, i) => val("share" + i));
            for (const k of ["expenses", "rates"])
              p[k] = Array.from(
                f.querySelectorAll('[data-row="' + k + '"]'),
              ).map((r) => {
                const v = (n) => r.querySelector('[name="' + n + '"]');
                const name = v("name").value.trim(),
                  amount = Number(v("amount").value);
                return k === "expenses"
                  ? { name, amount, period: v("period").value }
                  : {
                      name,
                      flat: amount,
                      confirmed_zero: v("confirmed_zero").checked,
                      bps: basis(v("bps")),
                      available: v("available").checked,
                    };
              });
            const selected = p.rates.find(r => r.name === p.pricing_rate && r.available);
            if (p.publish && selected && !(selected.flat || selected.bps || selected.confirmed_zero)) {
              find('[data-step="1"]').click();
              find("[data-edit-rates]").open = true;
              const target = [...f.querySelectorAll('[data-row="rates"]')][p.rates.indexOf(selected)];
              target.querySelector("[name=confirmed_zero]").focus();
              return officeInfo("Konfirmasi biaya toko Rp0 untuk " + selected.name + " atau isi tarifnya.");
            }
            if (p.allocation.reduce((a,b)=>a+b,0) !== 100) throw new Error("Pembagian laba harus tepat 100%. Cek langkah 4.");
            const signature = JSON.stringify(p);
            if (approvedPreview !== signature) {
              const version = editVersion;
              const result = await post("preview", {revision:d.revision, policy:p});
              if (version !== editVersion || n !== request || !f.isConnected) return;
              const {same, change, review} = result.totals;
              const panel = find("#lf-preview");
              panel.innerHTML = `<div class="border rounded p-3 my-2">
                <h5>Simulasi · belum disimpan</h5>
                <p>${esc(p.pricing_rate)} · ${rp(result.overhead)} operasional per pesanan · ${fmt(result.volume)} pesanan/bulan</p>
                <p>${same} tetap · ${change} berubah · ${review} perlu dicek. Perkiraan berdasarkan modal produk otomatis aktif saat ini, maksimal 50 contoh. Stok, pemasok dan aturan katalog bisa mengubah hasil.</p>
                <p>${p.publish ? "Harga di luar batas bisa disembunyikan setelah pengambilan berikutnya." : "Smart Pricing mati. Usulan di bawah hanya simulasi."}</p>
                ${table(["Produk","Sekarang","Usulan","Modal","Biaya bayar","Cadangan","Estimasi laba","Status"],
                  result.samples.map(r => [r.name,rp(r.current),rp(r.price),rp(r.cost),rp(r.fee),rp(r.reserve),rp(r.profit),r.review ? "Periksa" : "Sesuai"]))}
              </div>`;
              approvedPreview = signature;
              submit.textContent = "Simpan aturan yang ditinjau";
              panel.scrollIntoView({block:"nearest"});
              return;
            }
            if (
              !await officeConfirm(
                "Simpan revisi baru? Proteksi " +
                  (p.guard ? "aktif" : "mati") +
                  ", Smart Pricing " +
                  (p.publish ? "aktif" : "mati") +
                  ".",
              )
            )
              return;
            await post("policy", { revision: d.revision, policy: p });
          }
          await load(query);
        } catch (err) {
          officeInfo(err.message);
        } finally {
          submit.disabled = false;
        }
      };
    } catch (err) {
      root.textContent = err.message;
      const retry = document.createElement("button");
      retry.className = "btn btn-outline-secondary ms-2";
      retry.textContent = "Kembali ke bulan ini";
      retry.type = "button";
      retry.onclick = () => load();
      root.append(retry);
    }
  }
  return load();
};
