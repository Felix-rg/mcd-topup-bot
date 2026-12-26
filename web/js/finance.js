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
          "<tr>" + row.map((t) => "<td>" + esc(t) + "</td>").join("") + "</tr>",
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
  const row = (kind, v, locked = false) => {
    if (["categories","products"].includes(kind))
      return `<div data-row="${kind}" class="row g-2">${field("key", kind === "categories" ? "Kategori (mis. Pulsa)" : "Kode SKU", v.key, "text")}
      ${ruleFields(v.rule)}<div><button type="button" data-delete class="btn btn-outline-danger btn-sm">Hapus aturan</button></div></div>`;
    const exp = kind === "expenses";
    return `<div class="row g-2 mb-1" data-row="${kind}">${field("name", exp ? "Nama biaya" : "Penyedia", v.name, "text").replace("<input ", locked ? "<input readonly " : "<input " )}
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
            ${exp || locked ? "" : check("available", "Sertakan di simulasi", v.available)}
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
      <p>Contoh tarif Rp750 + 0,75%. Isi 750 di biaya tetap dan 0,75 di tarif. Gunakan angka dari akun merchant Anda.</p>
      <div><button type="button" class="btn btn-warning" data-import>Ambil tarif Tripay</button>
      <button type="button" class="btn btn-outline-secondary" data-connect>API & pemasok</button></div>
      <div data-offers aria-live="polite" class="my-2"></div>
      ${group("rates","Tambah tarif manual / pembanding",p.rates)}
      <small>Tripay adalah tarif cadangan. Pilih metode dari API untuk mengisi biayanya. Tarif manual penyedia lain hanya untuk simulasi. Perubahan berlaku setelah disimpan.</small>
                  <label class="col-sm-6">Tarif untuk usulan harga<select name="pricing_rate" class="form-select">${p.rates.filter(r => r.available).map(r => `<option ${r.name === p.pricing_rate ? "selected" : ""}>${esc(r.name)}</option>`).join("")}</select></label>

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
              ${["Games","Pulsa"].map(c => `<option ${p.auto_categories.length === 1 && p.auto_categories[0] === c ? "selected" : ""}>${c}</option>`).join("")}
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
    const names = Array.from(root.querySelectorAll('[data-row="rates"]'))
      .filter(r => r.querySelector('[name="available"]').checked)
      .map(r => r.querySelector('[name="name"]').value.trim()).filter(Boolean);
    pick.replaceChildren(...names.map(name => new Option(supported(name) ? name : name + " · simulasi saja", name)));
    if (names.includes(previous)) pick.value = previous;
    else pick.selectedIndex = -1;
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
  let request = 0;
  async function load(query = "") {
    const n = ++request;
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
      root.innerHTML = `<h4>Harga dan keuangan</h4>
                ${owner && cur === d.period ? '<section id="lf-pricing" class="border rounded p-3 my-3">Membaca aturan harga…</section>' : ""}
                ${owner && cur === d.period ? section("Atur harga dan biaya · 5 langkah · revisi " + d.revision, setup(d.policy)) : ""}
                ${form("filter", field("period", "Bulan pesanan (WIB)", d.period, "month") + field("search", "Cari SKU atau nama", params.get("search") || "", "text") + field("market", "Harga pesaing (opsional)", params.get("market")) + field("sample", "Contoh tagihan", params.get("sample") || 10000) + field("cash", "Kas bebas setelah kewajiban", params.get("cash")), "Hitung ulang")}
                <h3>${rp(t.profit)} <small class="fs-6">estimasi sebelum pajak · ${fmt(t.margin)}%</small></h3>
                <p>${t.success} sukses dari ${t.attempts} pesanan. Biaya tetap ${rp(t.fixed)} untuk ${fmt(d.volume)} pesanan atau ${rp(d.overhead)} per pesanan.</p>
                <p class="text-danger">${t.risk} pesanan merugi · ${t.open} pembayaran belum selesai · ${t.estimated} estimasi · ${t.missing} data biaya tidak lengkap</p>
                ${table(["Penjualan setelah diskon", "Modal", "Biaya merchant", "Biaya tetap", "Proyeksi akhir bulan", "Titik impas"], [[rp(t.sales), rp(t.cost), rp(t.fees), rp(t.fixed), rp(t.projection), t.breakeven == null ? "—" : fmt(t.breakeven) + " pesanan"]])}
                ${section(
                  "Kas dan pencairan",
                  table(
                    [
                      "Dana cocok",
                      "Belum cair",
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
                    (owner
                      ? form(
                          "settle",
                          field("order_id", "ID pesanan", "", "text") +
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
                ${section("Buku transaksi dan ekspor", "<button type='button' class='btn btn-outline-secondary mb-2' data-csv>Unduh CSV</button> <button type='button' class='btn btn-outline-secondary mb-2' data-xlsx>Unduh Excel</button><p>100 terbaru. Ekspor memuat seluruh pesanan yang dibayar atau dikembalikan.</p>" + table(headers, ledger.slice(0, 100)))}
                ${section(
                  "Simulasi biaya pembayaran",
                  table(
                    ["Penyedia", "Potongan", "Koneksi"],
                    d.simulation.map((r) => [
                      r.name,
                      rp(r.fee),
                      r.live ? "Adapter tersedia" : "Simulasi",
                    ]),
                  ),
                )}
                ${section(
                  "Rekomendasi harga",
                  "<p>50 produk aktif pertama dari katalog saat ini. Gunakan pencarian untuk membandingkan satu SKU dengan harga pesaing.</p>" +
                    table(
                      [
                        "SKU",
                        "Nama",
                        "Modal",
                        "Sekarang",
                        "Usulan",
                        "Sisa",
                        "Evaluasi",
                      ],
                      d.recommendations.map((r) => [
                        r.sku,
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

                <h5 class="mt-5">Laporan transaksi lama sebelum biaya operasional</h5>`;
      const panel=find("#lf-pricing");
      if(panel){
        void showPricing(panel,d.policy);
        if(openPricing){
          find("#lf-config").closest("details").open=true;
          panel.scrollIntoView({block:"start"});
          openPricing=false;
        }
      }
      updateGuide();
      refreshRates();
      let offers = [];
      let approvedPreview = "", editVersion = 0;
      function invalidate() {
        editVersion++;
        approvedPreview = "";
        const panel = find("#lf-preview");
        if (panel) {
          panel.replaceChildren();
          find('#lf-config [type="submit"]').textContent = "Pratinjau sebelum simpan";
        }
      }
      root.oninput = e => {
        if (!e.target.closest("#lf-config")) return;
        invalidate(); updateGuide();
        if (e.target.closest('[data-row="rates"]')) refreshRates();
      };
      root.onclick = async (e) => {
        const a = e.target.dataset;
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
            panel.textContent = offers.length ? "Pilih metode untuk mengisi formulir. Tarif belum disimpan." :
              "Tidak ada metode aktif dengan rincian biaya merchant lengkap. Tarif lama tetap.";
            offers.forEach((rate,i) => {
              const button = document.createElement("button");
              button.type = "button";
              button.className = "btn btn-outline-warning btn-sm m-1";
              button.dataset.offer = i;
              button.textContent = rate.name + " · " + rp(rate.flat) + " + " + fmt(rate.bps/100) + "%";
              panel.append(button);
            });
          } catch {
            panel.textContent = "Gagal membaca tarif. Periksa koneksi Tripay dan izin API. Tarif lama tetap.";
          } finally { e.target.disabled = false; }
          return;
        }
        if ("offer" in a) {
          const rate = offers[Number(a.offer)];
          const rows = Array.from(root.querySelectorAll('[data-row="rates"]'));
          const old = rows.find(r=>r.querySelector('[name=name]').value.trim().toLowerCase() === rate.name.toLowerCase());
          if (old && !await officeConfirm("Ganti tarif " + rate.name + " di formulir dengan angka dari API?")) return;
          if (!old && rows.length >= 20) return officeInfo("Maksimal 20 tarif. Hapus satu tarif dulu.");
          const html = row("rates",{...rate,available:true});
          if (old) old.outerHTML = html;
          else find('[data-rows=rates]').insertAdjacentHTML("beforeend",html);
          invalidate();
          updateGuide();
          refreshRates();
          find('[name=pricing_rate]').value = rate.name;
          find('[name=pricing_rate]').focus();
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
              { headers: { token } },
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
        if (f.id === "lf-filter") {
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
            if (
              !await officeConfirm(
                "Catat dana masuk? Referensi hanya dapat digunakan sekali.",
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
                const name = v("name").value,
                  amount = Number(v("amount").value);
                return k === "expenses"
                  ? { name, amount, period: v("period").value }
                  : {
                      name,
                      flat: amount,
                      bps: basis(v("bps")),
                      available: v("available").checked,
                    };
              });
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
                ${table(["Produk","Sekarang","Usulan","Modal","Biaya bayar","Cadangan","Sisa","Status"],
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
