// The existing admin client supplies authentication and HTML escaping.
window.financeLab = function (root, owner) {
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
  const row = (kind, v) => {
    const exp = kind === "expenses";
    return `<div class="row g-2 mb-1" data-row="${kind}">${field("name", exp ? "Biaya" : "Penyedia", v.name, "text")}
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
                : field("bps", "Tarif (70 = 0,7%)", v.bps)
            }
            ${exp ? "" : check("available", "Sertakan di simulasi", v.available)}
            <div><button type="button" data-delete class="btn btn-sm btn-outline-danger">Hapus baris</button></div></div>`;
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
  function setup(p) {
    const json = (name, title, v) =>
      `<label>${title}<textarea class="form-control font-monospace" rows="4" name="${name}">${esc(JSON.stringify(v, null, 2))}</textarea></label>`;
    return form(
      "config",
      `<p>Baris pertama wajib bernama Tripay. Gunakan Tripay:QRIS atau Tripay:BRIVA untuk tarif per metode jika biaya merchant belum tersedia. Tarif aktual diutamakan. Menambah nama penyedia hanya untuk simulasi, tanpa mengaktifkan koneksi.</p>
            ${["expenses", "rates"].map((k, i) => `<div><div data-rows="${k}">${p[k].map((v) => row(k, v)).join("")}</div><button class="btn btn-outline-secondary" type="button" data-add="${k}">+ ${i ? "Penyedia" : "Biaya"}</button></div>`).join("")}
            <label class="col-sm-6">Tarif untuk usulan harga<select name="pricing_rate" class="form-select">${p.rates.filter(r => r.available).map(r => `<option ${r.name === p.pricing_rate ? "selected" : ""}>${esc(r.name)}</option>`).join("")}</select></label>
            <label class="col-sm-6">Kategori harga otomatis<select name="scope" class="form-select">
              <option value="">Semua kategori Digiflazz</option>
              ${["Games","Pulsa"].map(c => `<option ${p.auto_categories.length === 1 && p.auto_categories[0] === c ? "selected" : ""}>${c}</option>`).join("")}
            </select></label>
            ${field("volume", "Pesanan sukses per bulan", p.volume)}
            ${field("budget", "Batas diskon bulanan (0 = tanpa batas)", p.budget)}
            ${field("max_change", "Batas perubahan harga (%)", p.max_change)}
            ${check("history", "Pakai volume bulan lalu bila tersedia", p.history)}
            <label>Strategi umum<select name="mode" class="form-select">${Object.entries(
              {
                balanced: "Seimbang",
                competitive: "Laba minimum",
                profit: "Target +20%",
                manual: "Manual",
              },
            )
              .map(
                ([k, v]) =>
                  `<option value="${k}" ${p.rule.mode === k ? "selected" : ""}>${v}</option>`,
              )
              .join("")}</select></label>
            ${Object.entries({
              minimum: "Laba minimum",
              target: "Target laba",
              target_bps: "Margin (100 = 1%)",
              step: "Pembulatan",
              reserve: "Cadangan",
              manual: "Harga manual",
            })
              .map(([k, v]) => field(k, v, p.rule[k]))
              .join("")}
            <p>Prioritas aturan SKU, kategori, lalu umum. Contoh aturan lengkap per kategori {"Pulsa":{"minimum":300,"target":750,"step":100,"reserve":50}}. Kolom yang kosong memakai nilai bawaan.</p>
            ${json("categories", "Aturan kategori (JSON)", p.categories)}${json("products", "Aturan SKU (JSON)", p.products)}
            ${splits.map((s, i) => field("share" + i, s + " (%)", p.allocation[i])).join("")}
            ${check("guard", "Periksa batas laba dan anggaran saat checkout", p.guard)}
            ${check("subsidy", "Izinkan diskon di bawah margin dengan anggaran terbatas", p.subsidy)}
            ${check("publish", "Terapkan Smart Pricing saat pengambilan harga Digiflazz berikutnya", p.publish)}
            <p>Di luar kategori terpilih atau saat fitur mati, harga mengikuti aturan katalog biasa pada pengambilan berikutnya. Tagihan aktif tetap sama. Proteksi checkout berlaku segera setelah disimpan.</p>
            <div id="lf-preview" role="status"></div>`,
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
  function refreshRates() {
    const pick = find('[name="pricing_rate"]');
    if (!pick) return;
    const previous = pick.value;
    const names = Array.from(root.querySelectorAll('[data-row="rates"]'))
      .filter(r => r.querySelector('[name="available"]').checked)
      .map(r => r.querySelector('[name="name"]').value.trim()).filter(Boolean);
    pick.replaceChildren(...names.map(name => new Option(name, name)));
    if (names.includes(previous)) pick.value = previous;
    else pick.selectedIndex = -1;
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
                ${owner && cur === d.period ? section("Aturan harga dan biaya · revisi " + d.revision, setup(d.policy)) : ""}
                <h5 class="mt-5">Laporan transaksi lama sebelum biaya operasional</h5>`;
      let approvedPreview = "";
      function invalidate() {
        approvedPreview = "";
        const panel = find("#lf-preview");
        if (panel) {
          panel.replaceChildren();
          find('#lf-config [type="submit"]').textContent = "Pratinjau sebelum simpan";
        }
      }
      root.oninput = e => {
        if (!e.target.closest("#lf-config")) return;
        invalidate();
        if (e.target.closest('[data-row="rates"]')) refreshRates();
      };
      root.onclick = async (e) => {
        const a = e.target.dataset;
        if (a.add)
          find('[data-rows="' + a.add + '"]').insertAdjacentHTML(
            "beforeend",
            row(a.add, { name: "", available: true }),
          );
        if ("delete" in a) e.target.closest("[data-row]").remove();
        if (a.add || "delete" in a) { invalidate(); refreshRates(); }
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
            alert(err.message);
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
              !confirm(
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
            for (const k of Object.keys(p.rule))
              p.rule[k] = k === "mode" ? data.get(k) : val(k);
            for (const k of ["categories", "products"])
              p[k] = JSON.parse(data.get(k));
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
                      bps: Number(v("bps").value),
                      available: v("available").checked,
                    };
              });
            const signature = JSON.stringify(p);
            if (approvedPreview !== signature) {
              const result = await post("preview", {revision:d.revision, policy:p});
              if (n !== request || !f.isConnected) return;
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
              !confirm(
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
          alert(err.message);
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
