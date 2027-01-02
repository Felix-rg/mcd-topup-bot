const trialStore = typeof location !== "undefined" && /^\/uji\/?$/.test(location.pathname);
const shopStorage = trialStore ? {
    getItem: key => sessionStorage.getItem("trial:"+key),
    setItem: (key,value) => sessionStorage.setItem("trial:"+key,value),
    removeItem: key => sessionStorage.removeItem("trial:"+key)
} : localStorage;

function shopRequest(path, options={}) {
    if (!trialStore) return fetch(path,options);
    if (path==="/api/promos/active") return Promise.resolve(Response.json({promos:[]}));
    if (path==="/api/storefront/stats") return Promise.resolve(Response.json({}));
    if (options.body && typeof options.body==="string") {
        const body = JSON.parse(options.body);
        for (const key of ["phone","target_id","nickname","customer_no","user_id","zone_id"]) delete body[key];
        options = {...options,body:JSON.stringify(body)};
    }
    if (["/topup","/api/postpaid/inquiry"].includes(path) && window.careGuest) options.headers = {...options.headers,"X-Care-Guest":window.careGuest()};
    const url = new URL("/uji"+path,location.origin);
    if (!url.pathname.startsWith("/uji/")) throw new Error("Alamat uji tidak valid.");
    return fetch(url,{...options,redirect:"error",cache:"no-store"});
}

async function simulateOutcome(decision) {
    if (!trialStore || !currentOrderId) return;
    try {
        const res=await shopRequest("/topup/"+encodeURIComponent(currentOrderId)+"/"+decision,{method:"POST"});
        if (!res.ok) throw new Error();
        await updateStatusRealtime();
    } catch {
        Swal.fire("Simulasi selesai atau sesi berubah","Muat ulang etalase untuk mencoba lagi.","info");
    }
}

function trialActions(order) {
    if (!trialStore) return "";
    if (!order.simulated) return `${/QRIS/i.test(order.payment_method) && !order.qr_url ? '<p>QR belum diterima. Status diperiksa otomatis setiap 15 detik.</p>' : ""}<p class="text-warning mt-3">Sandbox penyedia · Jangan bayar dengan uang asli. Gunakan simulator penyedia lalu cek status.</p><code>${escapeHtml(order.reference||"")}</code>`;
    return `<p class="text-warning mt-3">Simulasi lokal tanpa QR penyedia. Pilih hasil pembayaran.</p>
        <div class="d-flex gap-2 justify-content-center flex-wrap">
        <button class="btn btn-success" onclick="simulateOutcome('paid')">Berhasil</button>
        <button class="btn btn-outline-danger" onclick="simulateOutcome('failed')">Gagal</button>
        <button class="btn btn-outline-light" onclick="simulateOutcome('expired')">Kedaluwarsa</button></div>`;
}

let products = [];
let productCategories = [];
let providerIndex = {};
let selectedProvider = null;
let selectedSku = null;
let selectedItemName = null;
let selectedPrice = null;
let selectedProviderData = null;
let currentOrderId = null;
let currentOrderAccessToken = shopStorage.getItem("last_order_access_token") || "";
const ORDER_ACCESS_TOKENS_STORAGE_KEY = "order_access_tokens";
const MAX_STORED_ORDER_ACCESS_TOKENS = 10;
let checkoutIdempotencyKey = "";
let confirmModal;
let activePromos = [];
let initialPromos;
let appliedPromoCode = null;
let customerToken = shopStorage.getItem("customer_token") || "";
let currentCustomer = null;
const catalogPageSize = typeof window === "undefined" ? 10 :
    window.innerWidth >= 1800 ? 16 : window.innerWidth >= 1560 ? 14 : window.innerWidth >= 1260 ? 12 : 10;
let activeCategoryFilter = "Games";
let catalogLimit = catalogPageSize;
let finderLimit = catalogPageSize;
let catalogError = false;
let storefrontStats = {};
let paymentChannels = [];
let paymentChannelSource = "";
let paymentChannelLoading = false;
let paymentChannelLoadError = "";
let paymentChannelAbortController = null;
let paymentChannelRequestSequence = 0;
let currentPaymentQuote = null;
let paymentQuoteLoadingKey = "";
let paymentQuoteAbortController = null;
let paymentQuoteRequestSequence = 0;
let paymentQuoteRefreshTimer = null;
let paymentQuoteRefreshScheduled = false;
let paymentQuoteRequestPromise = null;
let paymentQuoteError = "";
let promoApplyInFlight = false;
let promoApplySequence = 0;
let promoRevalidationInFlight = false;
let promoRevalidationSequence = 0;
let lastConfirmedQuoteKey = "";
let lastConfirmedAmount = null;
let checkoutEnabled = false;
let attemptContext = "";
let selectedProduct = null;
let pendingPostpaidOrder = null;

// VARIABEL BARU: Kunci Anti-Kedip
let currentPopupStatus = null; 
let currentPopupPaymentKey = null;



function normalizeCheckoutSku(value) {
    return String(value ?? "").trim().toLowerCase();
}

function normalizePaymentCode(value) {
    return String(value ?? "").trim().toUpperCase();
}

function normalizeVoucherCode(value) {
    return String(value ?? "").trim().toUpperCase();
}

function isValidCheckoutPhone(value) {
    return String(value ?? "").replace(/\D/g, "").length >= 8;
}

function buildCheckoutQuotePayload(context = {}) {
    return {
        sku: normalizeCheckoutSku(context.sku),
        method: normalizePaymentCode(context.method),
        promo_code: normalizeVoucherCode(context.promoCode) || null,
        phone: String(context.phone ?? "").trim() || null,
        target_id: String(context.targetId ?? "").trim() || null,
    };
}

function buildCheckoutQuoteHeaders(token = "") {
    const headers = { "Content-Type": "application/json" };
    const normalizedToken = String(token || "").trim();
    if (normalizedToken) headers["customer-token"] = normalizedToken;
    return headers;
}

function storedOrderAccessTokens() {
    try {
        const parsed = JSON.parse(shopStorage.getItem(ORDER_ACCESS_TOKENS_STORAGE_KEY) || "{}");
        return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
    } catch (_) {
        return {};
    }
}

function saveOrderAccessToken(orderId, token) {
    const tokens = storedOrderAccessTokens();
    if (token) {
        delete tokens[orderId];
        tokens[orderId] = token;
        const retainedEntries = Object.entries(tokens).slice(-MAX_STORED_ORDER_ACCESS_TOKENS);
        shopStorage.setItem(ORDER_ACCESS_TOKENS_STORAGE_KEY, JSON.stringify(Object.fromEntries(retainedEntries)));
        return;
    }
    delete tokens[orderId];
    shopStorage.setItem(ORDER_ACCESS_TOKENS_STORAGE_KEY, JSON.stringify(tokens));
}

// A shared browser can hold both guest receipts and orders from a signed-in member.
function memberReceiptIds() {
    try {
        const ids = JSON.parse(shopStorage.getItem("member_receipts") || "[]");
        return Array.isArray(ids) ? ids.filter(id => typeof id === "string" && id) : [];
    } catch {
        return [];
    }
}

function markMemberReceipts(orders) {
    if (!customerToken || trialStore) return;
    const known = new Set([...memberReceiptIds(), ...orders.map(row => String(row.id))]);
    const retained = Object.keys(storedOrderAccessTokens()).filter(id => known.has(id));
    if (retained.length) shopStorage.setItem("member_receipts", JSON.stringify(retained));
    else shopStorage.removeItem("member_receipts");
}

function rememberOrderAccess(order) {
    const orderId = String(order?.id || "").trim();
    if (!orderId) return;
    currentOrderId = orderId;
    shopStorage.setItem("last_order_id", currentOrderId);
    currentOrderAccessToken = String(order?.order_access_token || "").trim();
    saveOrderAccessToken(orderId, currentOrderAccessToken);
    markMemberReceipts([order]);
    if (currentOrderAccessToken) {
        shopStorage.setItem("last_order_access_token", currentOrderAccessToken);
    } else {
        shopStorage.removeItem("last_order_access_token");
    }
}

function clearRememberedOrder(orderId = currentOrderId, keepReceipt = false) {
    const resolvedOrderId = String(orderId || "").trim();
    if (resolvedOrderId && !keepReceipt) saveOrderAccessToken(resolvedOrderId, "");

    const storedOrderId = shopStorage.getItem("last_order_id") || "";
    if (!resolvedOrderId || storedOrderId === resolvedOrderId) {
        shopStorage.removeItem("last_order_id");
        shopStorage.removeItem("last_order_access_token");
    }
    if (!resolvedOrderId || String(currentOrderId || "") === resolvedOrderId) {
        currentOrderId = null;
        currentOrderAccessToken = "";
    }
}

function orderAccessHeaders(orderId = currentOrderId) {
    const headers = {};
    const resolvedOrderId = String(orderId || "");
    const storedOrderId = shopStorage.getItem("last_order_id") || "";
    const storedToken = shopStorage.getItem("last_order_access_token") || "";
    const tokenMap = storedOrderAccessTokens();
    if (currentOrderAccessToken && resolvedOrderId === String(currentOrderId || "")) {
        headers["X-Order-Access-Token"] = currentOrderAccessToken;
    } else if (tokenMap[resolvedOrderId]) {
        headers["X-Order-Access-Token"] = tokenMap[resolvedOrderId];
    } else if (storedToken && resolvedOrderId === storedOrderId) {
        headers["X-Order-Access-Token"] = storedToken;
    }
    if (customerToken) headers["customer-token"] = customerToken;
    return headers;
}

const PROMO_REASON_MESSAGES = {
    PROMO_NOT_FOUND: "Kode promo tidak ditemukan.",
    PROMO_INACTIVE: "Kode promo sedang tidak aktif.",
    PROMO_NOT_STARTED: "Periode promo belum dimulai.",
    PROMO_EXPIRED: "Periode promo sudah berakhir.",
    PRODUCT_NOT_ELIGIBLE: "Promo tidak berlaku untuk produk yang dipilih.",
    PAYMENT_METHOD_NOT_ELIGIBLE: "Promo tidak berlaku untuk metode pembayaran yang dipilih.",
    MINIMUM_TRANSACTION_NOT_MET: "Minimum transaksi untuk promo belum terpenuhi.",
    CUSTOMER_LIMIT_REACHED: "Batas penggunaan promo untuk pelanggan ini sudah tercapai.",
    PHONE_LIMIT_REACHED: "Batas penggunaan promo untuk nomor WhatsApp ini sudah tercapai.",
    TARGET_LIMIT_REACHED: "Batas penggunaan promo untuk target ini sudah tercapai.",
    QUOTA_EXHAUSTED: "Kuota promo sudah habis.",
    BUDGET_EXHAUSTED: "Anggaran promo sudah habis.",
    PROMO_CONFLICT: "Promo tidak dapat digabungkan dengan promo lain.",
    MEMBER_LOGIN_REQUIRED: "Masuk ke akun untuk menggunakan promo ini.",
    GUEST_ONLY_PROMO: "Promo ini hanya berlaku untuk checkout tanpa akun.",
    NEW_CUSTOMER_ONLY: "Promo ini hanya berlaku untuk pelanggan baru.",
    EXISTING_CUSTOMER_ONLY: "Promo ini hanya berlaku untuk pelanggan yang sudah pernah bertransaksi.",
    CUSTOMER_NOT_TARGETED: "Promo ini tidak ditujukan untuk akun atau nomor Anda.",
    CUSTOMER_IDENTITY_REQUIRED: "Masukkan identitas pelanggan untuk menggunakan promo ini.",
    ACCOUNT_INACTIVE: "Akun Anda tidak aktif dan tidak dapat menggunakan promo member.",
    ELIGIBILITY_RULE_NOT_MET: "Syarat pelanggan untuk promo ini belum terpenuhi.",
    ACCOUNT_TOO_OLD: "Promo ini hanya berlaku untuk akun yang dibuat dalam batas waktu yang ditentukan.",
    FIRST_PURCHASE_ONLY: "Promo ini hanya berlaku untuk pembeli pertama yang belum pernah bertransaksi berhasil.",
    MIN_SUCCESSFUL_ORDERS_NOT_MET: "Jumlah transaksi berhasil Anda belum memenuhi syarat promo.",
    MIN_SUCCESSFUL_SPEND_NOT_MET: "Total transaksi berhasil Anda belum memenuhi syarat promo.",
    INVALID_ELIGIBILITY_RULE: "Aturan promo sedang tidak valid. Silakan pilih promo lain.",
    PHONE_REQUIRED: "Masukkan nomor WhatsApp untuk menggunakan promo ini.",
    TARGET_ID_REQUIRED: "Masukkan ID tujuan untuk menggunakan promo ini.",
    QUOTE_NOT_READY: "Tunggu perhitungan harga selesai",
    INVALID_TRANSACTION_CONTEXT: "Lengkapi data transaksi sebelum menggunakan promo.",
};

function structuredQuoteError(data, fallback = "Request tidak dapat diproses.") {
    const visited = new Set();

    function parse(value, depth = 0) {
        if (value === null || value === undefined || depth > 5) return { reasonCode: "", message: "" };
        if (typeof value === "string") return { reasonCode: "", message: value.trim() };
        if (Array.isArray(value)) {
            const parts = value.map((item) => parse(item, depth + 1)).filter((item) => item.message || item.reasonCode);
            return {
                reasonCode: parts.find((item) => item.reasonCode)?.reasonCode || "",
                message: [...new Set(parts.map((item) => item.message).filter(Boolean))].join(", "),
            };
        }
        if (typeof value !== "object" || visited.has(value)) return { reasonCode: "", message: "" };
        visited.add(value);

        const reasonCode = normalizePaymentCode(value.reason_code || value.reasonCode || "");
        const directMessage = typeof value.message === "string" ? value.message.trim() : "";
        const nested = parse(value.detail, depth + 1);
        const validationMessage = typeof value.msg === "string" ? value.msg.trim() : "";
        return {
            reasonCode: reasonCode || nested.reasonCode,
            message: directMessage || nested.message || validationMessage || "",
        };
    }

    const parsed = parse(data);
    const forceCanonicalReasonMessage = [
        "MEMBER_LOGIN_REQUIRED",
        "GUEST_ONLY_PROMO",
        "NEW_CUSTOMER_ONLY",
        "EXISTING_CUSTOMER_ONLY",
        "CUSTOMER_NOT_TARGETED",
        "CUSTOMER_IDENTITY_REQUIRED",
        "ACCOUNT_INACTIVE",
        "ELIGIBILITY_RULE_NOT_MET",
        "ACCOUNT_TOO_OLD",
        "FIRST_PURCHASE_ONLY",
        "MIN_SUCCESSFUL_ORDERS_NOT_MET",
        "MIN_SUCCESSFUL_SPEND_NOT_MET",
        "INVALID_ELIGIBILITY_RULE",
        "PHONE_REQUIRED",
        "TARGET_ID_REQUIRED",
    ].includes(parsed.reasonCode);
    return {
        reasonCode: parsed.reasonCode,
        message: (forceCanonicalReasonMessage ? PROMO_REASON_MESSAGES[parsed.reasonCode] : "")
            || parsed.message
            || PROMO_REASON_MESSAGES[parsed.reasonCode]
            || fallback,
    };
}

function deriveCheckoutControlState({
    sku,
    method,
    phone,
    loading = false,
    scheduled = false,
    quoteReady = false,
    quoteError = "",
    applying = false,
} = {}) {
    const missingSku = !normalizeCheckoutSku(sku);
    const missingMethod = !normalizePaymentCode(method);
    const missingPhone = !isValidCheckoutPhone(phone);
    const busy = Boolean(loading || scheduled || applying);
    const disabled = missingSku || missingMethod || missingPhone || busy || !quoteReady || Boolean(quoteError);
    let message = "";
    if (applying) message = "Memvalidasi promo dan menghitung total...";
    else if (missingSku) message = "Pilih nominal dulu sebelum apply promo.";
    else if (missingMethod) message = "Pilih metode pembayaran terlebih dahulu.";
    else if (missingPhone) message = "Masukkan nomor WhatsApp yang valid sebelum apply promo.";
    else if (quoteError) message = quoteError;
    else if (loading || scheduled || !quoteReady) message = "Tunggu perhitungan harga selesai";
    return { disabled, missingSku, missingMethod, missingPhone, busy, quoteReady: Boolean(quoteReady), message };
}

function selectionPromoTransition(typedCode, currentAppliedCode) {
    const revalidateCode = normalizeVoucherCode(typedCode || currentAppliedCode);
    return {
        clearAppliedPromo: true,
        revalidateCode,
        shouldRevalidate: Boolean(revalidateCode),
    };
}

function paymentMethodPromoTransition(nextMethod, typedCode, currentAppliedCode) {
    return {
        method: normalizePaymentCode(nextMethod),
        ...selectionPromoTransition(typedCode, currentAppliedCode),
    };
}

function isQuoteResponseCurrent(requestSequence, currentSequence, expectedKey, currentKey) {
    return requestSequence === currentSequence && expectedKey === currentKey;
}

function shouldUseFreeCheckout(quote) {
    if (!quote || quote.free_checkout !== true) return false;
    return Number(quote.payment_fee || 0) <= 0 && Number(quote.total || 0) <= 0;
}

function hasAuthoritativeQuoteTotals(rawData) {
    const data = rawData?.quote || rawData?.data || rawData || {};
    const product = data.product || {};
    const hasFinite = (values) => values.some((value) => value !== null && value !== undefined && value !== "" && Number.isFinite(Number(value)));
    return hasFinite([
        data.base_amount,
        data.final_amount,
        data.final_price,
        data.discounted_subtotal,
        data.pricing?.final_amount,
        product.price,
    ]) && hasFinite([
        data.payment_fee,
        data.admin_fee,
        data.fee,
        data.pricing?.payment_fee,
    ]) && hasFinite([
        data.total,
        data.total_amount,
        data.payable_amount,
        data.pricing?.total,
    ]);
}

function setStoreAvailability(enabled, message = "Pembelian dan deposit sedang ditutup. Pesanan sebelumnya tetap bisa dicek.") {
    checkoutEnabled = enabled;
    const notice = document.getElementById("storeNotice");
    notice.hidden = enabled;
    notice.textContent = enabled ? "" : message;
    for (const button of document.querySelectorAll("[data-needs-checkout]")) button.disabled = !enabled;
    if (!enabled) {
        document.getElementById("continuePaymentButton").textContent = "Pembelian sedang ditutup";
        document.getElementById("heroAction").textContent = "Lihat katalog";
        document.getElementById("footerPaymentChannels").textContent = "Pembayaran sedang ditutup";
        document.getElementById("homepagePaymentChannels").innerHTML =
            '<div class="empty-storefront">Pembayaran sedang ditutup. Kamu masih bisa mengecek pesanan sebelumnya.</div>';
    } else {
        loadPaymentChannels();
    }
}

function renderSupportLinks(data) {
    for (const link of document.querySelectorAll(".lx-support-links [data-channel]")) {
        const whatsapp = link.dataset.channel === "whatsapp";
        const value = whatsapp ? data.support_whatsapp : data.support_telegram;
        const pattern = whatsapp ? /^628[0-9]{8,11}$/ : /^[a-zA-Z][a-zA-Z0-9_]{4,31}$/;
        const detail = link.querySelector("small");
        link.hidden = typeof value !== "string" || !pattern.test(value);
        if (link.hidden) {
            link.removeAttribute("href");
            if (detail) detail.textContent = "";
            continue;
        }
        link.href = (whatsapp ? "https://wa.me/" : "https://t.me/") + value;
        if (detail) detail.textContent = whatsapp ? "+62 " + value.slice(2) : "@" + value;
    }
}

async function loadSiteBranding() {
    try {
        const res = await shopRequest("/api/site-settings");
        if (!res.ok) throw new Error("Status toko tidak tersedia");
        const data = await res.json();
        setStoreAvailability(data.checkout_enabled === true);
        renderSupportLinks(data);
        const support = document.getElementById("storeSupport");
        if (support && /^[^\s@?]+@[^\s@?]+\.[^\s@?]+$/.test(data.support_email || "")) {
            support.href = "mailto:" + data.support_email;
            support.textContent = data.support_email;
            support.hidden = false;
        }
        const siteName = data.site_name || "LIXAFA";
        const logoUrl = safeMediaUrl(data.logo_url || "");
        const footerLogo = document.querySelector(".footer-logo img");
        if (footerLogo && logoUrl) footerLogo.src = logoUrl;

        if (!document.querySelector('meta[name="lx-game"]')) document.title = `${siteName} | Top Up Game, Pulsa dan Produk Digital`;

        document.querySelectorAll("[data-site-name]").forEach((element) => {
            element.textContent = siteName;
        });

        document.querySelectorAll("[data-footer-text]").forEach((element) => {
            if (data.footer_text) element.textContent = data.footer_text;
        });

        document.querySelectorAll("[data-brand-logo]").forEach((element) => {
            element.innerHTML = "";
            if (logoUrl) {
                element.classList.add("has-image");
                const img = document.createElement("img");
                img.addEventListener("error", () => {
                    img.remove();
                    element.classList.remove("has-image");
                }, { once: true });
                img.alt = "";
                img.width = img.height = 256;
                img.src = logoUrl;
                element.appendChild(img);
            } else {
                element.classList.remove("has-image");
            }
        });
    } catch (err) {
        setStoreAvailability(false, "Status toko belum bisa dimuat. Muat ulang halaman untuk mencoba lagi.");
    }
}

function escapeHtml(value) {
    return String(value || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
}

function formatCurrency(value) {
    return "Rp " + Number(value || 0).toLocaleString("id-ID");
}

function numberOrFallback(value, fallback = 0) {
    const numeric = Number(value);
    return Number.isFinite(numeric) ? numeric : Number(fallback || 0);
}

function formatDate(value) {
    if (!value) return "-";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return escapeHtml(value);
    return date.toLocaleString("id-ID");
}

function isPaymentChannelResponseCurrent(requestSequence, currentSequence) {
    return requestSequence === currentSequence;
}

function derivePaymentChannelLoadState({ loading = false, error = "", channels = [] } = {}) {
    const available = Array.isArray(channels)
        ? channels.filter((channel) => channel?.active === true && channel?.maintenance !== true)
        : [];
    return {
        loading: Boolean(loading),
        error: String(error || ""),
        availableCount: available.length,
        canCheckout: !loading && !error && available.length > 0,
        showRetry: !loading && Boolean(error),
    };
}

function paymentIconLabel(channel) {
    const code = normalizePaymentCode(channel.code);
    if (code === "WALLET") return `<i class="fas fa-wallet"><svg aria-hidden="true" width="1em" height="1em" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 9V6H3v14h18v-4M3 6l15-4v4M22 11h-6v4h6z"/></svg></i> Wallet`;
    return escapeHtml(code);
}

function availablePaymentChannels() {
    return paymentChannels
        .filter((channel) => channel.active === true && channel.maintenance !== true);
}

function paymentLogoClass(code) {
    return normalizePaymentCode(code).toLowerCase().replace(/[^a-z0-9_-]/g, "");
}

function paymentBrand(channel, compact=false) {
    const label=escapeHtml(channel.name || channel.code || "Pembayaran");
    const src=safeMediaUrl(channel.icon_url);
    const code=normalizePaymentCode(channel.code);
    const path=/QR|DANA/.test(code)
        ? "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h3v3h-3z M21 13v5h-2v3h-5"
        : /VA|BANK/.test(code) ? "M2 9l10-6 10 6z M5 12v6m7-6v6m7-6v6M2 21h20"
        : "M3 5h18v14H3z M3 10h18 M6 15h4";
    return `<span class="lf-brand" title="${label}">
        ${src?`<img data-provider-logo src="${escapeHtml(src)}" referrerpolicy="no-referrer" alt="${label}" width="76" height="26">`:""}
        <span class="lf-brand-default"><svg aria-hidden="true" viewBox="0 0 24 24" width="19" height="19" stroke="currentColor" stroke-width="1.8" fill="none"><path d="${path}"/></svg>${compact?"":label}</span>
    </span>`;
}

document.addEventListener("error",event=>{
    if (event.target?.matches?.("img[data-provider-logo]")) event.target.remove();
    if (event.target?.matches?.("img[data-payment-qr]")) {
        event.target.replaceWith("Gambar QR gagal dimuat. Cek status tagihan sebelum mencoba lagi.");
    }
},true);

function renderPublicPaymentDisplays() {
    const channels = availablePaymentChannels();
    const homeContainer = document.getElementById("homepagePaymentChannels");
    const footerContainer = document.getElementById("footerPaymentChannels");
    const seenLogos = new Set();
    const visibleChannels = channels.filter(channel=>{
        if (normalizePaymentCode(channel.code)==="WALLET") return false;
        const url=safeMediaUrl(channel.icon_url);
        if (url && seenLogos.has(url)) return false;
        if (url) seenLogos.add(url);
        return true;
    });

    if (homeContainer) {
        if (!visibleChannels.length) {
            const message = paymentChannelLoading
                ? "Memuat metode pembayaran..."
                : (paymentChannelLoadError || "Metode pembayaran belum tersedia.");
            homeContainer.innerHTML = `
                <div class="empty-storefront">
                    ${escapeHtml(message)}
                    ${paymentChannelLoadError ? `<button type="button" class="btn btn-sm btn-outline-warning mt-2" data-retry-payment-channels>Coba Lagi</button>` : ""}
                </div>`;
        } else {
            const grouped = {};
            visibleChannels.forEach((channel) => {
                const group = channel.group || "Pembayaran";
                if (!grouped[group]) grouped[group] = [];
                grouped[group].push(channel);
            });
            homeContainer.innerHTML = Object.entries(grouped).map(([group, items]) => `
                <div class="payment-group">
                    <div class="payment-group-title">${escapeHtml(group)}</div>
                    <div class="payment-logos">
                        ${items.map((channel) => {
                            const code = normalizePaymentCode(channel.code);
                            return `<div class="payment-logo ${escapeHtml(paymentLogoClass(code))}">${paymentBrand(channel)}</div>`;
                        }).join("")}
                    </div>
                </div>
            `).join("");
        }
    }

    if (footerContainer) {
        footerContainer.innerHTML = visibleChannels.length
            ? visibleChannels.slice(0, 12).map((channel) => `<span class="fp-logo">${paymentBrand(channel)}</span>`).join("")
            : `<span class="fp-logo">${escapeHtml(paymentChannelLoading ? "Memuat..." : "Belum tersedia")}</span>`;
    }
}

function getSelectedBaseAmount() {
    const context = getCheckoutQuoteContext();
    if (isSelectedPostpaid()) return pendingPostpaidOrder?.key === context.key ? Number(pendingPostpaidOrder.base_amount) : 0;
    const quote = currentPaymentQuote?.key === context.key ? currentPaymentQuote : null;
    return Number(quote?.base_amount ?? selectedPrice ?? 0);
}

function isFreeCheckoutAmount(amount = getSelectedBaseAmount()) {
    void amount;
    const context = getCheckoutQuoteContext();
    const quote = currentPaymentQuote?.key === context.key ? currentPaymentQuote : null;
    return Boolean(selectedSku) && !isSelectedPostpaid() && shouldUseFreeCheckout(quote);
}

function paymentMethodDisplay(method) {
    const normalized = normalizePaymentCode(method);
    if (normalized === "FREE_PROMO") return "Promo Gratis";
    if (normalized === "WALLET") return "Wallet LIXAFA";
    return getPaymentChannelByCode(normalized)?.name || normalized || "-";
}

function getPaymentChannelByCode(code) {
    const normalized = normalizePaymentCode(code);
    return availablePaymentChannels().find((channel) => normalizePaymentCode(channel.code) === normalized) || null;
}

function channelAvailability(channel, amount) {
    const numericAmount = Number(amount || 0);
    const min = Number(channel?.minimum_amount || 0);
    const max = Number(channel?.maximum_amount || 0);

    if (channel?.active === false) {
        return { enabled: false, note: "Tidak tersedia" };
    }
    if (!numericAmount || numericAmount <= 0) {
        return { enabled: true, note: "" };
    }
    if (channel.amount_ranges?.length && !channel.amount_ranges.some(([lo,hi]) => numericAmount >= lo && (!hi || numericAmount <= hi))) {
        return {enabled:false, note:"Nominal di luar batas QRIS. Pilih metode lain."};
    }
    if (min && numericAmount < min) {
        return { enabled: false, note: `Min ${formatCurrency(min)}` };
    }
    if (max && numericAmount > max) {
        return { enabled: false, note: `Maks ${formatCurrency(max)}` };
    }
    return { enabled: true, note: "" };
}

// Comparison is keyed by subtotal. It never authorizes a checkout.
let feePreview = null;

function resetFeePreview() {
    if (!feePreview) return;
    clearTimeout(feePreview.timer);
    feePreview.controller.abort();
    feePreview = null;
}

function previewFees(amount) {
    if (!selectedSku || !Number.isSafeInteger(amount) || amount <= 0 || !paymentChannels.length) {
        resetFeePreview();
        return;
    }
    if (feePreview?.amount === amount && Date.now() < feePreview.expires) return;
    resetFeePreview();
    const batch = { amount, controller: new AbortController(), fees: null, expires: Infinity };
    feePreview = batch;
    batch.timer = setTimeout(async () => {
        try {
            const res = await shopRequest("/api/payment/fees?amount=" + amount, {
                signal: batch.controller.signal, cache: "no-store"
            });
            if (!res.ok) throw new Error();
            const payload = await res.json();
            if (payload.amount !== amount || !payload.fees) throw new Error();
            batch.fees = payload.fees;
        } catch {
            batch.fees = {};
        }
        if (batch !== feePreview) return;
        batch.expires = Date.now() + (Object.keys(batch.fees).length ? 60000 : 10000);
        renderPaymentChannels();
    }, 120);
}

function paymentFeeLabel(channel, amount) {
    const method = normalizePaymentCode(channel?.code);
    if (!selectedSku) return "Pilih nominal";
    if (method === "WALLET") return "Tanpa admin";
    if (!amount) return "Menunggu tagihan";
    const context = getCheckoutQuoteContext();
    const quote = isSelectedPostpaid() ? pendingPostpaidOrder : currentPaymentQuote;
    const selected = method === context.method && quote?.key === context.key;
    const fee = selected ? quote.payment_fee : feePreview?.fees?.[method];
    if (Number.isSafeInteger(fee) && fee >= 0) return fee ? `+ ${formatCurrency(fee)}` : "Rp0";
    return feePreview?.fees ? "Biaya belum tersedia" : "Menghitung…";
}

function renderPaymentChannels() {
    const container = document.getElementById("payment-options-container");
    if (!container) return;
    const amount = getSelectedBaseAmount();
    previewFees(amount);
    const currentMethodInput = document.getElementById("method");

    if (isFreeCheckoutAmount(amount)) {
        container.innerHTML = `
            <div class="payment-group-title-txn">Promo Gratis</div>
            <div class="payment-option-txn active" role="status" aria-label="Promo gratis, pembayaran tidak diperlukan">
                <div class="payment-option-left-txn">
                    <span class="payment-option-logo-txn"><i class="fas fa-gift"><svg aria-hidden="true" width="1em" height="1em" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 8h18v4H3zM5 12v9h14v-9M12 21V8C2 8 6-3 12 8c6-11 10 0 0 0"/></svg></i> FREE</span>
                    <div class="payment-option-copy">
                        <span style="font-size:12px;">Promo Gratis</span>
                        <small class="payment-option-note">Tidak perlu pembayaran Tripay</small>
                    </div>
                </div>
                <div class="payment-option-right-txn">
                    <span class="payment-option-fee">Langsung diproses</span>
                    <div class="radio-circle"></div>
                </div>
            </div>`;
        return;
    }

    const channels = availablePaymentChannels();
    const currentMethod = normalizePaymentCode(currentMethodInput?.value);
    if (!channels.length) {
        if (currentMethodInput && currentMethodInput.value) {
            const transition = paymentMethodPromoTransition(
                "",
                document.getElementById("promo_code")?.value,
                appliedPromoCode,
            );
            currentMethodInput.value = transition.method;
            pendingPostpaidOrder = null;
            appliedPromoCode = null;
            restoreSelectedSkuPricing();
            invalidatePaymentQuote();
        }
        const message = paymentChannelLoading
            ? "Memuat metode pembayaran..."
            : (paymentChannelLoadError || "Metode pembayaran belum tersedia.");
        container.innerHTML = `
            <div class="empty-storefront">
                ${escapeHtml(message)}
                ${paymentChannelLoadError ? `<button type="button" class="btn btn-sm btn-outline-warning mt-2" data-retry-payment-channels>Coba Lagi</button>` : ""}
            </div>`;
        return;
    }
    if (trialStore) {
        const priority = c => !c.provider_test ? 2 : /^TRIPAY_QRIS/.test(c.code) ? 0 : 1;
        channels.sort((a,b)=>priority(a)-priority(b));
    }
    const firstEnabled = channels.find((channel) => channelAvailability(channel, amount).enabled);
    const resolvedMethod = channels.some((channel) => normalizePaymentCode(channel.code) === currentMethod && channelAvailability(channel, amount).enabled)
        ? currentMethod
        : normalizePaymentCode(firstEnabled?.code);

    let automaticTransition = null;
    if (currentMethodInput && currentMethodInput.value !== resolvedMethod) {
        automaticTransition = paymentMethodPromoTransition(
            resolvedMethod,
            document.getElementById("promo_code")?.value,
            appliedPromoCode,
        );
        currentMethodInput.value = automaticTransition.method;
        pendingPostpaidOrder = null;
        appliedPromoCode = null;
        restoreSelectedSkuPricing();
        invalidatePaymentQuote();
    }

    const grouped = {};
    channels.forEach((channel) => {
        const group = channel.group || "Pembayaran";
        if (!grouped[group]) grouped[group] = [];
        grouped[group].push(channel);
    });
    container.innerHTML = Object.entries(grouped).map(([group, items], groupIndex) => `
        <div class="payment-group-title-txn" style="${groupIndex ? "margin-top:14px;" : ""}">${escapeHtml(group)}</div>
        ${items.map((channel, index) => {
            const code = normalizePaymentCode(channel.code);
            const availability = channelAvailability(channel, amount);
            const isActive = code === resolvedMethod && availability.enabled;
            const feeLabel = paymentFeeLabel(channel, amount);
            return `
                <button type="button" class="payment-option-txn ${isActive ? "active" : ""} ${availability.enabled ? "" : "disabled"}"
                    data-payment-method="${escapeHtml(code)}" aria-pressed="${isActive ? "true" : "false"}"
                    aria-label="${escapeHtml(`${channel.name || code}, ${feeLabel}${availability.note ? `, ${availability.note}` : ""}`)}"
                    ${availability.enabled ? "" : "disabled aria-disabled=\"true\""}>
                    <div class="payment-option-left-txn">
                        ${paymentBrand(channel,true)}
                        <div class="payment-option-copy">
                            <span style="font-size:12px;">${escapeHtml(channel.name || code)}</span>
                            ${availability.note ? `<small class="payment-option-note">${escapeHtml(availability.note)}</small>` : ""}
                        </div>
                    </div>
                    <div class="payment-option-right-txn">
                        <span class="payment-option-fee ${availability.enabled ? "" : "muted"}">${escapeHtml(feeLabel)}</span>
                        <div class="radio-circle"></div>
                    </div>
                </button>`;
        }).join("")}
    `).join("");
    if (feePreview?.fees && channels.some(c=>!Number.isSafeInteger(feePreview.fees[normalizePaymentCode(c.code)]) && c.code !== "WALLET")) {
        container.insertAdjacentHTML("beforeend",'<button type="button" class="btn btn-outline-warning btn-sm mt-2" data-refresh-fees>Coba lagi biaya yang belum tersedia</button>');
        container.querySelector("[data-refresh-fees]").onclick = () => { resetFeePreview(); renderPaymentChannels(); };
    }
    if (trialStore && channels.some(c=>c.provider_test && /^TRIPAY_/.test(c.code))) {
        container.insertAdjacentHTML("beforeend",'<button type="button" class="btn btn-sm btn-outline-warning mt-2" data-retry-payment-channels>Muat ulang metode Tripay</button><small class="d-block mt-2">Perubahan di Tripay bisa perlu 1 menit. Batas nominal berlaku setelah diskon.</small>');
    }
    if (trialStore && !channels.some(c=>c.provider_test && /^TRIPAY_QRIS/.test(c.code))) {
        container.insertAdjacentHTML("beforeend",'<p class="small text-warning mt-2">QRIS Tripay belum tersedia di sesi ini. Untuk menguji QR, simpan akun Tripay Sandbox dan buka etalase dari browser owner.</p>');
    }
    if (automaticTransition?.method && selectedSku && !isSelectedPostpaid()) {
        scheduleBaseQuoteThenPromoRevalidation(automaticTransition.revalidateCode, 0);
    }
}

async function loadPaymentChannels() {
    resetFeePreview();
    if (paymentChannelAbortController) paymentChannelAbortController.abort();
    const controller = new AbortController();
    paymentChannelAbortController = controller;
    const requestSequence = ++paymentChannelRequestSequence;
    paymentChannelLoading = true;
    paymentChannelLoadError = "";
    paymentChannels = [];
    paymentChannelSource = "";
    renderPaymentChannels();
    renderPublicPaymentDisplays();
    try {
        const res = await shopRequest("/api/payment/channels", {
            signal: controller.signal,
            cache: "no-store",
        });
        const data = await res.json();
        if (!res.ok || data.success !== true) {
            throw new Error(data.message || "Metode pembayaran gagal dimuat dari server.");
        }
        if (!isPaymentChannelResponseCurrent(requestSequence, paymentChannelRequestSequence)) return;
        paymentChannels = Array.isArray(data.channels) ? data.channels : [];
        if (!paymentChannels.some((channel) => channel?.active === true && channel?.maintenance !== true)) {
            throw new Error("Tidak ada metode pembayaran aktif yang tersedia.");
        }
        paymentChannelSource = data.source || "";
    } catch (error) {
        if (error.name === "AbortError" || !isPaymentChannelResponseCurrent(requestSequence, paymentChannelRequestSequence)) return;
        console.error("Gagal memuat metode pembayaran:", error);
        paymentChannels = [];
        paymentChannelSource = "";
        paymentChannelLoadError = error.message || "Metode pembayaran gagal dimuat.";
    } finally {
        if (!isPaymentChannelResponseCurrent(requestSequence, paymentChannelRequestSequence)) return;
        paymentChannelLoading = false;
        paymentChannelAbortController = null;
        renderPaymentChannels();
        renderPublicPaymentDisplays();
        updateCheckoutSummary();
    }
}

async function customerFetch(url, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (customerToken) headers["customer-token"] = customerToken;
    const res = await shopRequest(url, { ...options, headers });
    const data = await res.json().catch(() => null);
    if (!res.ok || !data || typeof data !== "object") {
        const error = new Error(data?.detail || data?.message || "Data akun belum bisa dimuat.");
        error.status = res.status;
        throw error;
    }
    return data;
}

let accountRequest = 0;

function clearMemberDetails() {
    ++accountRequest;
    for (const id of ["wa_pembeli", "user_id", "zone_id", "promo_code", "input_cek_pesanan",
                       "customer_profile_name", "customer_profile_email", "customer_profile_password"]) {
        const input = document.getElementById(id);
        if (input) input.value = "";
    }
    for (const id of ["customer_account_name", "customer_account_phone", "memberInitials",
                       "customer_wallet_balance", "customer_order_rows", "customer_wallet_rows"]) {
        document.getElementById(id)?.replaceChildren();
    }
    clearTrackingResult();
    for (const id of memberReceiptIds()) {
        if (currentOrderId === id) {
            clearTimeout(statusTimer);
            ++statusSequence;
        }
        clearRememberedOrder(id);
    }
    shopStorage.removeItem("member_receipts");
    clearTimeout(typingTimer);
    ++nicknameSequence;
    const player = document.getElementById("player-nickname");
    player.textContent = player.dataset.name = "";
    document.getElementById("nickname-box").style.display = "none";
    document.getElementById("customer_dashboard_panel").style.display = "none";
    document.getElementById("customer_auth_panel").hidden = false;
    document.getElementById("accountLoadState").hidden = true;
    pendingPostpaidOrder = null;
    appliedPromoCode = null;
    lastConfirmedQuoteKey = "";
    invalidatePaymentQuote();
}

function setCustomerSession(token, customer) {
    const previousCustomerId = currentCustomer?.id || null;
    const previousPhone = document.getElementById("wa_pembeli")?.value || "";
    if (customerToken && customerToken !== token) clearMemberDetails();
    const transition = selectionPromoTransition(document.getElementById("promo_code")?.value, appliedPromoCode);
    if (customerToken !== (token || "")) {
        window.resetProgram?.();
        window.dispatchEvent(new Event("care-reset"));
        const gifts = document.getElementById("memberGifts");
        if (gifts) {
            gifts.hidden = true;
            gifts.querySelector("form").inert = false;
            gifts.querySelector("form").reset();
            gifts.querySelector("[role=status]").textContent = "";
            gifts.querySelector("#memberVouchers").replaceChildren();
        }
    }
    customerToken = token || "";
    currentCustomer = customer || null;
    if (customerToken) shopStorage.setItem("customer_token", customerToken);
    else shopStorage.removeItem("customer_token");
    const navLabel = document.getElementById("customer_nav_label");
    if (navLabel) navLabel.textContent = currentCustomer ? (currentCustomer.name || "Akun") : "Akun";
    const waInput = document.getElementById("wa_pembeli");
    if (waInput && currentCustomer?.phone) waInput.value = currentCustomer.phone;
    if (selectedSku && (previousCustomerId !== (currentCustomer?.id || null) || previousPhone !== (waInput?.value || ""))) {
        appliedPromoCode = null;
        restoreSelectedSkuPricing();
        invalidatePaymentQuote();
        updateCheckoutSummary({ refresh: false });
        scheduleBaseQuoteThenPromoRevalidation(transition.revalidateCode);
    }
}

async function loadCustomerSession() {
    if (!customerToken) {
        setCustomerSession("", null);
        return;
    }
    const token = customerToken;
    const request = accountRequest;
    try {
        const data = await customerFetch("/api/customer/me");
        if (token === customerToken && request === accountRequest && data.customer) {
            setCustomerSession(token, data.customer);
        }
    } catch (error) {
        if (token === customerToken && request === accountRequest && [401, 403].includes(error.status)) {
            window.customerLogout(true);
        }
    }
}

async function loadStorefrontStats() {
    try {
        const res = await shopRequest("/api/storefront/stats");
        if (!res.ok) return;
        storefrontStats = await res.json();
        const successRate = Number(storefrontStats.success_rate || 0);
        const successOrders = Number(storefrontStats.success_orders || 0);
        const productCount = Number(storefrontStats.active_products || 0);
        const promoCount = Number(storefrontStats.active_promos || 0);
        const successRateNode = document.getElementById("storefront_success_rate");
        const successOrdersNode = document.getElementById("storefront_success_orders");
        const productCountNode = document.getElementById("storefront_product_count");
        const promoCountNode = document.getElementById("storefront_promo_count");
        if (successRateNode) successRateNode.textContent = successRate ? `${successRate.toLocaleString("id-ID")}% sukses` : "Cek status pesanan kapan saja";
        if (successOrdersNode) successOrdersNode.textContent = successOrders ? `${successOrders.toLocaleString("id-ID")} order sukses` : "Lacak dengan ID pesanan";
        if (productCountNode) productCountNode.textContent = productCount ? `${productCount.toLocaleString("id-ID")} produk aktif` : "Katalog sedang disiapkan";
        if (promoCountNode) promoCountNode.textContent = promoCount ? `${promoCount.toLocaleString("id-ID")} promo aktif` : "Belum ada promo aktif";
    } catch (error) {
        console.error("Gagal memuat statistik storefront:", error);
    }
}

let googleCredential = "";
let authBusy = false;
let googleVersion = 0;

function resetGoogleSignup() {
    googleCredential = "";
    document.getElementById("googleComplete").reset();
    document.getElementById("googleEmail").textContent = "";
    document.getElementById("googleComplete").hidden = true;
    document.getElementById("passwordAccess").hidden = false;
    document.getElementById("authFeedback").textContent = "";
}

async function authenticateCustomer(action, payload) {
    if (authBusy) return;
    authBusy = true;
    const feedback = document.getElementById("authFeedback");
    const buttons = document.querySelectorAll("#customer_auth_panel button[type=submit]");
    buttons.forEach(button => button.disabled = true);
    feedback.textContent = "";
    try {
        const response = await shopRequest("/api/customer/" + action, {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify(payload),
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
            feedback.textContent = typeof data.detail === "string" ? data.detail :
                (data.message || "Cek kembali data akunmu dan coba lagi.");
            return;
        }
        if (action === "google" && data.needs_phone) {
            googleCredential = payload.credential;
            document.getElementById("passwordAccess").hidden = true;
            document.getElementById("googleComplete").hidden = false;
            document.getElementById("googleEmail").textContent = data.email;
            document.getElementById("googlePhone").focus();
            return;
        }
        if (!data.token || !data.customer) throw new Error();
        document.getElementById("customerLoginTab").reset();
        document.getElementById("customerRegisterTab").reset();
        resetGoogleSignup();
        setCustomerSession(data.token, data.customer);
        await window.loadCustomerAccount();
    } catch {
        feedback.textContent = "Belum bisa terhubung. Coba lagi sebentar.";
    } finally {
        authBusy = false;
        buttons.forEach(button => button.disabled = false);
    }
}

async function prepareGoogleLogin() {
    const version = ++googleVersion;
    const access = document.getElementById("googleAccess");
    const button = document.getElementById("googleButton");
    access.hidden = true;
    button.replaceChildren();
    if (location.protocol !== "https:" || customerToken) return;
    try {
        const response = await shopRequest("/api/customer/google/config", {cache: "no-store"});
        if (!response.ok) return;
        const config = await response.json();
        if (!config.enabled || config.origin !== location.origin || version !== googleVersion) return;
        if (!window.google?.accounts?.id) {
            await new Promise((resolve, reject) => {
                const script = document.createElement("script");
                script.src = "https://accounts.google.com/gsi/client";
                script.async = true;
                script.onload = resolve;
                script.onerror = reject;
                document.head.appendChild(script);
            });
        }
        if (version !== googleVersion || customerToken) return;
        const client = window.google.accounts.id;
        client.initialize({
            client_id: config.client_id, nonce: config.nonce, auto_select: false,
            callback: ({credential}) => {
                if (credential && version === googleVersion && !customerToken) {
                    authenticateCustomer("google", {credential});
                }
            },
        });
        access.hidden = false;
        client.renderButton(button, {
            type: "standard", theme: "filled_black", size: "large", text: "continue_with",
            shape: "pill", locale: "id", width: Math.min(380, button.clientWidth),
        });
    } catch {
        if (version === googleVersion) access.hidden = true;
    }
}

function bindCustomerAuth() {
    const modal = document.getElementById("customerAccountModal");
    const value = id => document.getElementById(id).value;
    const bind = (id, action, payload) => {
        document.getElementById(id).addEventListener("submit", event => {
            event.preventDefault();
            authenticateCustomer(action, payload());
        });
    };
    bind("customerLoginTab", "login", () => ({
        phone: value("customer_login_phone"), password: value("customer_login_password"),
    }));
    bind("customerRegisterTab", "register", () => ({
        name: value("customer_register_name").trim(), phone: value("customer_register_phone"),
        email: value("customer_register_email").trim() || null, password: value("customer_register_password"),
    }));
    bind("googleComplete", "google", () => ({credential: googleCredential, phone: value("googlePhone")}));
    document.getElementById("googleCancel").addEventListener("click", resetGoogleSignup);
    modal.addEventListener("shown.bs.modal", prepareGoogleLogin);
    modal.addEventListener("hidden.bs.modal", () => {
        ++googleVersion;
        resetGoogleSignup();
        document.getElementById("customer_login_password").value = "";
        document.getElementById("customer_register_password").value = "";
    });
    modal.addEventListener("shown.bs.tab", () => {
        document.getElementById("authFeedback").textContent = "";
    });
}

window.customerLogout = function(expired = false) {
    setCustomerSession("", null);
    window.loadCustomerAccount();
    const login = document.getElementById("loginTab");
    bootstrap.Tab.getOrCreateInstance(login).show();
    if (document.getElementById("customerAccountModal").classList.contains("show")) {
        login.focus();
        prepareGoogleLogin();
    }
    if (expired) document.getElementById("authFeedback").textContent = "Sesi berakhir. Silakan masuk kembali.";
}

window.createWalletOpenPayment = async function() {
    if (!checkoutEnabled) return Swal.fire("Deposit ditutup", "Silakan coba lagi nanti.", "info");
    if (!customerToken) {
        Swal.fire("Login Diperlukan", "Login customer dulu untuk membuat kode deposit wallet.", "warning");
        return;
    }
    const amountPrompt = await Swal.fire({
        title: "Nominal Deposit",
        input: "number",
        inputLabel: "Masukkan nominal saldo yang ingin ditambahkan",
        inputPlaceholder: "Contoh: 50000",
        inputAttributes: { min: 1000, step: 1000 },
        showCancelButton: true,
        confirmButtonText: "Buat Invoice",
        cancelButtonText: "Batal",
        background: "#111111",
        color: "#f5f5f5",
        confirmButtonColor: "#C19B32",
        inputValidator: (value) => {
            const amount = Number(value || 0);
            if (!amount || amount < 1000) return "Minimal deposit Rp 1.000.";
            return null;
        }
    });
    if (!amountPrompt.isConfirmed) return;

    const amount = Math.floor(Number(amountPrompt.value || 0));
    try {
        const data = await customerFetch("/api/customer/wallet/open-payment", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ method: "QRIS", amount })
        });
        if (data.payment_creation_pending) {
            return Swal.fire("Tagihan sedang diperiksa", `Simpan referensi ${data.merchant_ref}. Jangan buat deposit lagi sampai statusnya jelas.`, "info");
        }
        const amountInfo = data.type === "invoice"
            ? `<div class="small text-muted mt-3">Saldo masuk: <strong>Rp ${Number(data.amount || 0).toLocaleString("id-ID")}</strong><br>Biaya payment: Rp ${Number(data.payment_fee || 0).toLocaleString("id-ID")}<br>Total bayar: <strong>Rp ${Number(data.total || 0).toLocaleString("id-ID")}</strong></div>`
            : "";
        Swal.fire({
            title: data.type === "invoice" ? "Invoice Deposit Wallet" : (data.reused ? "Kode Deposit Wallet" : "Deposit Wallet Dibuat"),
            html: `${renderPaymentGuide(data)}${amountInfo}<p class="small text-muted mt-3 mb-0">Setelah pembayaran berhasil, saldo otomatis masuk lewat callback. Jika belum masuk, tekan Sync Saldo.</p>`,
            background: "#111111",
            color: "#f5f5f5",
            confirmButtonColor: "#C19B32"
        });
    } catch (error) {
        Swal.fire("Gagal", error.message, "error");
    }
}

window.syncWalletOpenPayment = async function() {
    if (!customerToken) return;
    try {
        const data = await customerFetch("/api/customer/wallet/sync-open-payment", { method: "POST" });
        await window.loadCustomerAccount();
        Swal.fire("Sync Selesai", `${Number(data.credited || 0)} transaksi deposit dikreditkan.`, "success");
    } catch (error) {
        Swal.fire("Gagal Sync", error.message, "error");
    }
}

function accountEmpty(title, description, action = "") {
    return `<div class="member-empty">
        <svg aria-hidden="true" viewBox="0 0 60 60" fill="none" stroke="#f1ca70" stroke-width="2" stroke-linejoin="round">
          <circle cx="30" cy="30" r="29" fill="#f8ce6610" stroke="none"/>
          <path d="M15 21l15-7 15 7v18l-15 8-15-8zM15 21l15 8 15-8M30 29v18M23 17l15 8v7"/>
          <path d="M47 7v10m-5-5h10M9 32v6m-3-3h6"/>
        </svg>
        <strong>${title}</strong><p>${description}</p>${action}</div>`;
}

function renderMemberActivity(orders, ledger) {
    const labels = new Map(Object.entries({
        PAID:"Lunas", UNPAID:"Belum dibayar", EXPIRED:"Kedaluwarsa", FAILED:"Gagal",
        SUCCESS:"Berhasil", PROCESSING:"Diproses", PENDING:"Menunggu", REFUNDED:"Dana dikembalikan", REFUND:"Dana dikembalikan",
        CANCELED:"Dibatalkan", CANCELLED:"Dibatalkan", WAITING_BALANCE:"Sedang diproses",
        PENDING_PROVIDER:"Menunggu pemasok", CREDIT:"Saldo masuk", DEBIT:"Saldo keluar"
    }));
    const label = value => escapeHtml(labels.get(value) || value || "—");
    document.getElementById("customer_order_rows").innerHTML = orders.length
        ? orders.map(order => `
            <article class="member-row">
                <div><strong>${escapeHtml(order.product_name || order.nominal || "-")}</strong>
                    <small>${escapeHtml(order.provider || "")} · ${formatDate(order.created_at)}</small>
                    <small>#${escapeHtml(String(order.id || "").slice(0, 10))}</small>
                </div>
                <b>${formatCurrency(order.amount || 0)}</b>
                <div class="member-actions">
                    <span data-paid="${order.payment_status === "PAID"}">Pembayaran · ${order.payment_review?"Diperiksa":label(order.payment_status)}<br>Top up · ${label(order.topup_status)}</span>
                    <button class="btn btn-outline-warning" data-care-open="${escapeHtml(order.id)}">Bantuan</button>
                    <button class="btn btn-outline-light" data-track-order-id="${escapeHtml(order.id)}">Lacak</button>
                    ${!order.payment_review && order.payment_status === "UNPAID" ? `<button class="btn btn-warning" data-track-order-id="${escapeHtml(order.id)}">Bayar</button>` : ""}
                </div>
            </article>`).join("")
        : accountEmpty("Belum ada pesanan", "Pesanan pertamamu akan muncul di sini.",
            '<button type="button" class="btn btn-warning" id="memberBrowse" data-bs-dismiss="modal">Lihat produk →</button>');
    document.getElementById("memberBrowse")?.addEventListener("click", () => {
        document.getElementById("customerAccountModal").addEventListener("hidden.bs.modal",
            () => scrollToSection("produk-section"), {once:true});
    });
    document.getElementById("customer_wallet_rows").innerHTML = ledger.length
        ? ledger.map(entry => `<article class="member-row">
            <div><strong>${label(entry.entry_type)}</strong><small>${escapeHtml(entry.note || "")}</small>
            <small>${formatDate(entry.created_at)}</small></div>
            <div class="text-end"><strong>${formatCurrency(entry.amount || 0)}</strong>
            <small>Saldo ${formatCurrency(entry.balance_after || 0)}</small></div>
        </article>`).join("")
        : accountEmpty("Belum ada aktivitas saldo", "Riwayat isi saldo dan pembayaran akan muncul di sini.");
}

function renderGifts(vouchers) {
    const root = document.getElementById("memberGifts");
    if (!root) return;
    root.hidden = trialStore;
    if (trialStore) return;
    const message = root.querySelector("[role=status]");
    const form = root.querySelector("form");
    const member = customerToken;
    form.onsubmit = async e=>{
        e.preventDefault();
        if (form.inert || member !== customerToken) return;
        form.inert=true;
        try {
            const result = await customerFetch("/api/customer/redeem",{
                method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({code:form.elements.code.value.trim()})
            });
            if (member !== customerToken) return;
            message.textContent = result.kind==="wallet" ? "Saldo bertambah "+formatCurrency(result.amount)+"." :
                "Voucher siap dipakai. Salin kode di bawah dan masukkan saat checkout.";
            form.reset();
            await window.loadCustomerAccount();
        } catch (error) { if (member === customerToken) message.textContent=error.message; }
        finally { if (member === customerToken) form.inert=false; }
    };
    const list=document.getElementById("memberVouchers");
    list.innerHTML=vouchers.map(v=>{
        const date=new Date(v.expires_at.replace(" ","T").replace(/Z?$/,"Z")).toLocaleString("id-ID",{timeZone:"Asia/Jakarta"});
        return `<div class="mt-3 pt-2 border-top border-secondary"><strong>Potongan ${formatCurrency(v.amount)}</strong>
            <small class="d-block">Min. belanja ${formatCurrency(v.minimum)} · Sekali pakai sampai ${escapeHtml(date)} WIB</small>
            <button class="btn btn-sm btn-outline-warning mt-2" type="button" data-copy="${escapeHtml(v.code)}">Salin ${escapeHtml(v.code)}</button></div>`;
    }).join("");
    list.onclick=async e=>{
        const code=e.target.closest("[data-copy]")?.dataset.copy;
        if (!code) return;
        try {
            await navigator.clipboard.writeText(code);
            if (member === customerToken) message.textContent="Kode disalin. Tempel di kolom promo saat checkout.";
        } catch { if (member === customerToken) message.textContent="Kode promo kamu "+code; }
    };
}

window.loadCustomerAccount = async function() {
    const authPanel = document.getElementById("customer_auth_panel");
    const dashboardPanel = document.getElementById("customer_dashboard_panel");
    const state = document.getElementById("accountLoadState");
    if (!authPanel || !dashboardPanel || !state) return;

    const request = ++accountRequest;
    state.hidden = true;
    if (!customerToken) {
        authPanel.hidden = false;
        dashboardPanel.style.display = "none";
        return;
    }

    const loadingToken = customerToken;
    authPanel.hidden = true;
    if (dashboardPanel.style.display === "none") {
        state.hidden = false;
        state.querySelector("[role=status]").textContent = "Memuat akun…";
        state.querySelector("button").hidden = true;
    }
    try {
        const [me, wallet, orders] = await Promise.all([
            customerFetch("/api/customer/me"),
            customerFetch("/api/customer/wallet"),
            customerFetch("/api/customer/orders")
        ]);
        if (request !== accountRequest || loadingToken !== customerToken) return;
        if (!me.customer || wallet.balance == null || !Array.isArray(orders.orders)) {
            throw new Error("Data akun belum lengkap.");
        }
        state.hidden = true;
        currentCustomer = me.customer;
        authPanel.hidden = true;
        dashboardPanel.style.display = "block";
        document.querySelector("#customerAccountModal .btn-close").focus();
        document.getElementById("customer_account_name").textContent = currentCustomer.name || "Customer";
        document.getElementById("memberInitials").textContent = (currentCustomer.name || "L")
            .trim().split(/\s+/).slice(0,2).map(word => Array.from(word)[0]).join("").toUpperCase();
        document.getElementById("customer_account_phone").textContent =
            (currentCustomer.phone || "").replace(/^(\+?\d{3})\d+(\d{3})$/, "$1 •••• $2");
        const privacy = document.getElementById("balancePrivacy");
        function showBalance(masked) {
            privacy.setAttribute("aria-pressed", String(masked));
            privacy.setAttribute("aria-label", masked ? "Tampilkan saldo" : "Sembunyikan saldo");
            document.getElementById("customer_wallet_balance").textContent =
                masked ? "Rp •••••" : formatCurrency(wallet.balance || 0);
        }
        showBalance(privacy.getAttribute("aria-pressed") === "true");
        privacy.onclick = () => showBalance(privacy.getAttribute("aria-pressed") !== "true");
        if (document.getElementById("customer_profile_name")) document.getElementById("customer_profile_name").value = currentCustomer.name || "";
        if (document.getElementById("customer_profile_email")) document.getElementById("customer_profile_email").value = currentCustomer.email || "";
        if (document.getElementById("customer_profile_password")) document.getElementById("customer_profile_password").value = "";
        setCustomerSession(customerToken, { ...currentCustomer, wallet_balance: wallet.balance || 0 });

        markMemberReceipts(orders.orders);
        renderMemberActivity(orders.orders, wallet.ledger || []);
        renderGifts(wallet.vouchers || []);
        window.showProgram?.();
    } catch (error) {
        if (request !== accountRequest || loadingToken !== customerToken) return;
        if ([401, 403].includes(error.status)) {
            window.customerLogout(true);
            return;
        }
        dashboardPanel.style.display = "none";
        state.hidden = false;
        state.querySelector("[role=status]").textContent = "Data akun belum bisa dimuat. Kamu masih masuk.";
        state.querySelector("button").hidden = false;
    }
}

window.saveCustomerProfile = async function() {
    const token = customerToken;
    if (!token) return;
    try {
        const payload = {
            name: document.getElementById("customer_profile_name").value,
            email: document.getElementById("customer_profile_email").value
        };
        const password = document.getElementById("customer_profile_password").value;
        if (password) payload.password = password;

        const data = await customerFetch("/api/customer/me", {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        if (token !== customerToken) return;
        setCustomerSession(token, data.customer);
        await window.loadCustomerAccount();
        if (token === customerToken) Swal.fire("Profil Disimpan", "Data akun berhasil diperbarui.", "success");
    } catch (error) {
        if (token !== customerToken) return;
        if ([401, 403].includes(error.status)) return window.customerLogout(true);
        Swal.fire("Gagal", error.message, "error");
    }
}

window.trackOrderFromAccount = function(orderId) {
    const accountModal = bootstrap.Modal.getInstance(document.getElementById("customerAccountModal"));
    if (accountModal) accountModal.hide();
    const input = document.getElementById("input_cek_pesanan");
    if (input) input.value = orderId;
    const modal = bootstrap.Modal.getOrCreateInstance(document.getElementById("modalCekPesanan"));
    modal.show();
    cekStatusPesanan();
}

function findCheckoutProduct(sku) {
    const normalizedSku = normalizeCheckoutSku(sku);
    return products.find((item) => normalizeCheckoutSku(item.sku) === normalizedSku)
        || (selectedProviderData?.items || []).find((item) => normalizeCheckoutSku(item.sku) === normalizedSku)
        || null;
}

function handleCheckoutIdentityChange() {
    const transition = selectionPromoTransition(document.getElementById("promo_code")?.value, appliedPromoCode);
    pendingPostpaidOrder = null;
    appliedPromoCode = null;
    restoreSelectedSkuPricing();
    invalidatePaymentQuote();
    updateCheckoutSummary({ refresh: false });
    if (selectedSku && !isSelectedPostpaid()) {
        scheduleBaseQuoteThenPromoRevalidation(transition.revalidateCode);
    }
}

function bindStorefrontInteractions() {
    const trackingInput = document.getElementById("input_cek_pesanan");
    const trackingModal = document.getElementById("modalCekPesanan");
    document.getElementById("trackingForm")?.addEventListener("submit", (event) => {
        event.preventDefault();
        if (!trackingRequest) cekStatusPesanan();
    });
    trackingInput?.addEventListener("input", clearTrackingResult);
    trackingModal?.addEventListener("shown.bs.modal", () => {
        if (!trackingInput.value) trackingInput.focus();
    });
    trackingModal?.addEventListener("hidden.bs.modal", () => {
        clearTrackingResult();
        trackingInput.value = "";
    });

    const promoGrid = document.getElementById("promoCampaignGrid");
    promoGrid?.addEventListener("click", (event) => {
        const button = event.target.closest("[data-promo-index]");
        if (!button || !promoGrid.contains(button)) return;
        const promo = activePromos[Number(button.dataset.promoIndex)];
        if (promo) handlePromoCta(promo.resolved_cta_url || promo.cta_url || "");
    });

    const categoryBar = document.getElementById("categoryFilterBar");
    categoryBar?.addEventListener("click", (event) => {
        const button = event.target.closest("[data-category]");
        if (!button || !categoryBar.contains(button)) return;
        setCategoryFilter(button.dataset.category || "ALL");
    });

    const gameList = document.getElementById("game-list");
    gameList?.addEventListener("click", (event) => {
        const button = event.target.closest("[data-provider-name]");
        if (!button || !gameList.contains(button)) return;
        const providerName = button.dataset.providerName || "";
        if (providerName) openGameOrder(providerName, button.dataset.productCategory);
    });

    const nominalGrid = document.getElementById("nominal-grid");
    nominalGrid?.addEventListener("click", (event) => {
        const button = event.target.closest("[data-sku]");
        if (!button || button.disabled || !nominalGrid.contains(button)) return;
        const product = findCheckoutProduct(button.dataset.sku);
        if (!product) return;
        selectSku(
            product.sku,
            product.name,
            numberOrFallback(product.price, 0),
            numberOrFallback(product.original_price, product.price || 0),
            button,
        );
    });

    const paymentContainer = document.getElementById("payment-options-container");
    paymentContainer?.addEventListener("click", (event) => {
        const button = event.target.closest("[data-payment-method]");
        if (!button || button.disabled || !paymentContainer.contains(button)) return;
        selectPayment(button.dataset.paymentMethod || "QRIS", button);
    });

    document.addEventListener("click", (event) => {
        const paymentRetryButton = event.target.closest("[data-retry-payment-channels]");
        if (paymentRetryButton) {
            loadPaymentChannels();
            return;
        }
        const button = event.target.closest("[data-copy-payment-value]");
        if (button) {
            copyPaymentValue(button.dataset.copyPaymentValue || "", button);
            return;
        }
        const orderButton = event.target.closest("[data-track-order-id]");
        if (orderButton) window.trackOrderFromAccount(orderButton.dataset.trackOrderId || "");
    });

    bindCatalogSearch();
    document.getElementById("moreProducts")?.addEventListener("click", () => {
        catalogLimit += catalogPageSize;
        renderGameList(true);
    });
    document.querySelectorAll('#footer a[href="#home"],#footer a[href="#cara-topup"]').forEach(link =>
        link.addEventListener("click", event => {
            event.preventDefault();
            scrollToSection(link.hash.slice(1));
        }));
    if (location.hash === "#cek-pesanan") bootstrap.Modal.getOrCreateInstance(trackingModal).show();
    document.getElementById("applyPromoButton")?.addEventListener("click", () => window.applyPromoCode());
    document.getElementById("retryQuoteButton")?.addEventListener("click", () => retryCheckoutQuote());

    const promoInput = document.getElementById("promo_code");
    promoInput?.addEventListener("input", () => {
        const typedCode = normalizeVoucherCode(promoInput.value);
        if (appliedPromoCode && typedCode !== normalizeVoucherCode(appliedPromoCode)) {
            appliedPromoCode = null;
            restoreSelectedSkuPricing();
            const feedback = document.getElementById("promo_code_feedback");
            if (feedback) {
                feedback.textContent = typedCode ? "Kode berubah. Tekan Pakai untuk memvalidasi ulang." : "";
                feedback.style.color = "var(--muted)";
            }
        }
        invalidatePaymentQuote();
        updateCheckoutSummary();
    });
    promoInput?.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
            event.preventDefault();
            const applyButton = document.getElementById("applyPromoButton");
            if (applyButton?.disabled || promoApplyInFlight) return;
            window.applyPromoCode();
        }
    });

    document.getElementById("wa_pembeli")?.addEventListener("input", handleCheckoutIdentityChange);
    document.getElementById("dynamic-input-container")?.addEventListener("input", (event) => {
        if (!event.target.matches("#user_id, #zone_id")) return;
        handleCheckoutIdentityChange();
        cekNicknameOtomatis();
    });
}

document.addEventListener("DOMContentLoaded", () => {
    confirmModal = new bootstrap.Modal(document.getElementById('confirmModal'));
    bindStorefrontInteractions();
    if (trialStore) {
        document.querySelectorAll('[data-bs-target="#customerAccountModal"]').forEach(el=>el.remove());
        document.body.insertAdjacentHTML("afterbegin",`<aside style="position:fixed;inset:0 0 auto;z-index:20000;background:#ffce62;color:#15120c;text-align:center;font:bold 12px/26px system-ui;pointer-events:none">MODE UJI · Tanpa pembayaran atau pengiriman asli</aside>`);
        document.getElementById("navbar").style.top="26px";
        document.body.style.paddingTop="26px";
        document.getElementById("promo_code")?.setAttribute("placeholder","Coba kode COBA · diskon 10%");
        const phone=document.getElementById("wa_pembeli");
        if (phone) phone.value="080000000000";
        document.getElementById("wa_pembeli")?.insertAdjacentHTML("afterend",'<small class="text-warning">Gunakan data contoh. Promo COBA memberi diskon uji 10%. Biaya simulasi Rp500.</small>');
    } else bindCustomerAuth();
    loadSiteBranding();

    loadProducts();
    initialPromos = loadActivePromos();
    if (!trialStore) loadCustomerSession();
    loadStorefrontStats();
    syncCheckoutControls();

    const lastOrderId = shopStorage.getItem("last_order_id");


    if (lastOrderId) {
        currentOrderId = lastOrderId;
        currentOrderAccessToken = shopStorage.getItem("last_order_access_token") || "";
        currentPopupStatus = null; // Reset status popup
        currentPopupPaymentKey = null;
        
        Swal.fire({
            title: 'Melacak Tagihan...',
            html: '<div class="spinner-border text-primary my-3"></div><br><p>Mohon tunggu, kami sedang melacak status pesanan terakhir.</p>',
            showConfirmButton: false,
            allowOutsideClick: false,
            allowEscapeKey: false
        });
        
        updateStatusRealtime(); 
    }
});

async function loadActivePromos() {
    const container = document.getElementById("promoCampaignGrid");
    if (container) {
        container.innerHTML = `<div class="empty-storefront">Memuat promo aktif...</div>`;
    }
    try {
        const res = await shopRequest("/api/promos/active");
        if (!res.ok) throw new Error("Gagal memuat promo aktif");
        const data = await res.json();
        activePromos = Array.isArray(data.promos) ? data.promos : [];
        renderPromoCampaigns();
    } catch (err) {
        console.error("Gagal memuat promo aktif:", err);
        if (container) {
            container.innerHTML = `<div class="empty-storefront">Promo belum berhasil dimuat. Silakan cek halaman promo atau coba lagi nanti.</div>`;
        }
    }
}

function renderPromoCampaigns() {
    const container = document.getElementById("promoCampaignGrid");
    if (!container) return;

    const summary = document.getElementById("promoSummary");
    if (summary) summary.textContent = activePromos.length
        ? "Cek syarat dan masa berlaku voucher sebelum bayar."
        : "Belum ada promo aktif. Cek lagi nanti, ya.";
    if (!activePromos.length) {
        container.replaceChildren();
        return;
    }

    const campaignPromos = activePromos.slice(0, 6);
    container.innerHTML = campaignPromos.map((promo, promoIndex) => {
        const badge = promo.badge || (promo.rule_type === "price" ? "Diskon" : "Info");
        const desc = promo.description || "Promo terbatas, cek detail dan periode promo sekarang.";
        const ctaText = (promo.cta_text || "Lihat Promo").trim();
        const ctaUrl = resolvePromoActionUrl(promo.resolved_cta_url || promo.cta_url || "");
        const ctaButton = ctaUrl
            ? `<button type="button" class="btn btn-sm btn-warning mt-2" data-promo-index="${promoIndex}"
                aria-label="${escapeHtml(`${ctaText}: ${promo.title || "Promo LIXAFA"}`)}">${escapeHtml(ctaText)}</button>`
            : "";
        return `
            <div class="promo-campaign-card">
                <div>
                    <div class="promo-campaign-badge">${escapeHtml(badge)}</div>
                    <div class="promo-campaign-title">${escapeHtml(promo.title || "Promo LIXAFA")}</div>
                    <div class="promo-campaign-desc">${escapeHtml(desc)}</div>
                </div>
                <div>
                    <div class="promo-campaign-meta">
                        <span>${promo.discount_type === "percent" ? `${Number(promo.discount_value || 0).toLocaleString("id-ID")}% OFF` : (promo.discount_type === "fixed" ? `Potongan Rp ${Number(promo.discount_value || 0).toLocaleString("id-ID")}` : "Promo Spesial")}</span>
                        <span>${promo.target_scope ? `Target: ${escapeHtml(promo.target_scope)}` : ""}</span>
                    </div>
                    ${ctaButton}
                </div>
            </div>`;
    }).join("");
}

let waitingPromoLink = "";
let catalogReady = false;

function visitPromoCatalog(url) {
    if (!/^\/#produk-section(?:\?|$)/.test(url)) return false;
    if (!catalogReady) {
        waitingPromoLink = url;
        scrollToSection("produk-section");
        return true;
    }
    const params = new URLSearchParams(url.split("?")[1] || "");
    const sku = params.get("sku"), brand = params.get("provider"), category = params.get("category");
    const same = (a,b) => String(a).toLowerCase() === String(b).toLowerCase();
    if (category === "ALL" && !sku && !brand) { setCategoryFilter("ALL"); scrollToSection("produk-section"); return true; }
    const matches = [];
    for (const c of productCategories) {
        if (category && !same(c.name,category)) continue;
        for (const p of c.providers) {
            if (brand && !same(p.name,brand)) continue;
            if (sku && !p.items.some(i=>same(i.sku,sku))) continue;
            matches.push({name:p.name,category:c.name});
        }
    }
    if ((brand || sku) && matches.length===1) {
        const match = matches[0];
        openGameOrder(match.name,match.category);
        if (!sku) return true;
        const card = [...document.querySelectorAll("#nominal-grid [data-sku]")].find(el=>same(el.dataset.sku,sku));
        if (card && !card.disabled) {
            card.click();
            return true;
        }
    }
    if (brand && matches.length>1) { openFinder(brand); return true; }
    if (matches.length && category) setCategoryFilter(matches[0].category);
    else if (brand || category || sku) setCategoryFilter("ALL");
    scrollToSection("produk-section");
    if ((sku || brand || category) && (!matches.length || sku)) {
        const notice=document.createElement("p");
        notice.className="text-warning";
        notice.setAttribute("role","status");
        notice.textContent="Produk promo belum tersedia. Silakan pilih produk lain di katalog.";
        document.getElementById("game-list").prepend(notice);
    }
    return true;
}

window.handlePromoCta = function(rawUrl) {
    const ctaUrl = resolvePromoActionUrl(rawUrl);
    if (!ctaUrl || visitPromoCatalog(ctaUrl)) return;

    if (ctaUrl.startsWith("#")) {
        const sectionId = ctaUrl.slice(1);
        if (sectionId) {
            scrollToSection(sectionId);
        }
        return;
    }

    if (ctaUrl.startsWith("modal:")) {
        const modalId = ctaUrl.slice("modal:".length);
        const modalElement = document.getElementById(modalId);
        if (modalElement) {
            const modal = new bootstrap.Modal(modalElement);
            modal.show();
        }
        return;
    }

    if (ctaUrl.startsWith("game:")) {
        const provider = ctaUrl.slice("game:".length).trim();
        if (provider) {
            openGameOrder(provider);
        }
        return;
    }

    if (ctaUrl === "order" || ctaUrl === "/order") {
        const section = document.getElementById("produk-section");
        if (section) {
            showHome();
            section.scrollIntoView({ behavior: "smooth", block: "start" });
        }
        return;
    }

    const safeUrl = safeHref(ctaUrl);
    if (safeUrl && !safeUrl.startsWith("#")) {
        window.open(safeUrl, "_blank", "noopener");
        return;
    }

    const section = document.getElementById(ctaUrl);
    if (section) {
        scrollToSection(ctaUrl);
    }
}

async function loadProducts() {
    const container = document.getElementById("game-list");
    if (container) {
        container.innerHTML = `<div class="empty-storefront">Memuat katalog produk...</div>`;
    }
    try {
        const res = await shopRequest(trialStore ? "/api/products" : "/api/products?compact=true");
        if (!res.ok) throw new Error("Gagal mengambil data produk");
        const data = await res.json();
        if (Array.isArray(data)) {
            products = data;
            productCategories = [];
        } else {
            productCategories = Array.isArray(data.categories) ? data.categories : [];
            products = Array.isArray(data.products) ? data.products :
                productCategories.flatMap(c => c.providers.flatMap(p => p.items || []));
        }
        if (!productCategories.length) productCategories = groupFlatCatalog(products);
        providerIndex = Object.create(null);
        for (const category of productCategories) {
            for (const provider of category.providers || []) {
                provider.category = category.name;
                const key = (provider.name || "").toLowerCase();
                providerIndex[key] ??= provider;
            }
        }
        catalogReady = true;
        catalogError = false;
        if (!productCategories.some(c => c.name === activeCategoryFilter && c.providers?.length)) {
            activeCategoryFilter = productCategories.find(c => c.providers?.length)?.name || "ALL";
        }
        renderGameList();
        renderFinder();
        const deep = document.querySelector('meta[name="lx-game"]')?.content;
        const link = deep && !window.location.hash ? "/#produk-section?category=Games&provider=" + encodeURIComponent(deep) : "/" + window.location.hash;
        visitPromoCatalog(waitingPromoLink || link);
        waitingPromoLink = "";
    } catch (e) {
        catalogError = true;
        renderFinder();
        console.error("Error load products:", e);
        if (container) {
            container.innerHTML = `<div class="empty-storefront">Katalog produk belum berhasil dimuat. Silakan muat ulang halaman atau coba lagi beberapa saat lagi.</div>`;
        }
    }
}

function normalizeUrl(url) {
    return resolvePromoActionUrl(url);
}

function hasUnsafeUrlCharacters(value) {
    return /[\\\u0000-\u001F\u007F]/.test(value) || /%(?:0[0-9a-f]|1[0-9a-f]|7f)/i.test(value);
}

function isProtocolRelativeUrl(value) {
    return /^\/\//.test(value);
}

function safeWebUrl(rawUrl, { allowHash = false, allowRelative = true, externalHttpsOnly = true } = {}) {
    const value = String(rawUrl || "").trim();
    if (!value || hasUnsafeUrlCharacters(value) || isProtocolRelativeUrl(value)) return "";
    if (allowHash && /^#[A-Za-z][A-Za-z0-9_.:-]*$/.test(value)) return value;

    let candidate = value;
    const hasScheme = /^[A-Za-z][A-Za-z0-9+.-]*:/.test(candidate);
    if (!hasScheme) {
        if (!allowRelative) return "";
        candidate = candidate.startsWith("/") ? candidate : `/${candidate.replace(/^\/+/, "")}`;
    }

    try {
        const parsed = new URL(candidate, window.location.origin);
        if (!["http:", "https:"].includes(parsed.protocol) || parsed.username || parsed.password) return "";
        const isSameOrigin = parsed.origin === window.location.origin;
        if (!isSameOrigin && externalHttpsOnly && parsed.protocol !== "https:") return "";
        if (isSameOrigin) return `${parsed.pathname || "/"}${parsed.search || ""}${parsed.hash || ""}`;
        return parsed.href;
    } catch (_) {
        return "";
    }
}

function resolvePromoActionUrl(rawUrl) {
    const value = String(rawUrl || "").trim();
    if (!value || hasUnsafeUrlCharacters(value) || isProtocolRelativeUrl(value)) return "";
    if (/^#[A-Za-z][A-Za-z0-9_.:-]*$/.test(value)) return value;
    if (/^modal:[A-Za-z][A-Za-z0-9_.:-]*$/.test(value)) return value;
    if (value.startsWith("game:") && value.slice("game:".length).trim()) return value;
    if (value === "order" || value === "/order") return "order";
    return safeWebUrl(value, { allowHash: true, allowRelative: true, externalHttpsOnly: true });
}

function safeHref(url) {
    return safeWebUrl(url, { allowHash: true, allowRelative: true, externalHttpsOnly: true });
}

function safeMediaUrl(url) {
    return safeWebUrl(url, { allowHash: false, allowRelative: true, externalHttpsOnly: true });
}

function paymentDeadline(value) {
    if (!value) return "";
    const raw = String(value).trim();
    let date = null;
    if (/^\d+$/.test(raw)) {
        const numeric = Number(raw);
        date = new Date((raw.length <= 10 ? numeric * 1000 : numeric));
    } else {
        // Database timestamps without an offset are UTC.
        date = new Date(/^\d{4}-\d\d-\d\d[T ]\d\d:\d\d(:\d\d(\.\d+)?)?$/.test(raw)
            ? raw.replace(" ", "T") + "Z" : raw);
    }
    return Number.isFinite(date.getTime()) && date.getTime() > 0 ? date.getTime() : null;
}

function formatPaymentExpiry(value) {
    const deadline = paymentDeadline(value);
    return deadline ? new Date(deadline).toLocaleString("id-ID") : "";
}

function refreshPaymentTimers() {
    const timers = document.querySelectorAll("[data-payment-deadline]");
    if (!timers.length) {
        window.clearInterval(paymentTimerId);
        paymentTimerId = null;
        return;
    }
    timers.forEach(node => {
        const seconds = Math.ceil((Number(node.dataset.paymentDeadline) - Date.now()) / 1000);
        const parts = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60];
        node.textContent = seconds > 0
            ? "Sisa waktu " + parts.map(n => String(n).padStart(2, "0")).join(":")
            : "Batas bayar lewat. Jangan bayar lagi. Cek status pesanan.";
        if (seconds <= 0) {
            if (node.nextElementSibling?.matches(".payment-guide")) node.nextElementSibling.hidden = true;
            node.removeAttribute("data-payment-deadline");
        }
    });
}
let paymentTimerId = null;

function paymentTimer(value) {
    const deadline = paymentDeadline(value);
    if (deadline && paymentTimerId === null) {
        paymentTimerId = window.setInterval(refreshPaymentTimers, 1000);
        window.requestAnimationFrame(refreshPaymentTimers);
    }
    return deadline ? `<div class="text-warning fw-bold mt-2" data-payment-deadline="${deadline}"></div>` : "";
}

function normalizeInstructionSteps(value) {
    if (!value) return [];
    if (Array.isArray(value)) return value;
    if (typeof value === "string") return [value];
    if (typeof value === "object") {
        return value.steps || value.step || value.instructions || value.content || value.description || [];
    }
    return [];
}

function instructionText(value) {
    if (!value) return "";
    if (typeof value === "string") return value;
    if (typeof value === "object") {
        return value.title || value.step || value.description || value.content || value.text || value.name || JSON.stringify(value);
    }
    return String(value);
}

function renderPaymentInstructions(instructions) {
    const items = Array.isArray(instructions) ? instructions : [];
    if (!items.length) return "";

    return `
        <div class="mt-3 text-start">
            <div class="small fw-bold text-warning mb-2">Instruksi Pembayaran</div>
            <div class="accordion accordion-flush" id="paymentInstructionAccordion">
                ${items.map((item, index) => {
                    const title = escapeHtml(instructionText(item) || `Instruksi ${index + 1}`);
                    const steps = normalizeInstructionSteps(item);
                    const stepsHtml = steps.length
                        ? `<ol class="mb-0 ps-3">${steps.map((step) => `<li class="mb-1">${escapeHtml(instructionText(step))}</li>`).join("")}</ol>`
                        : `<div class="small text-muted">${title}</div>`;
                    return `
                        <div class="accordion-item bg-transparent text-light border-secondary">
                            <h2 class="accordion-header">
                                <button class="accordion-button ${index ? "collapsed" : ""} bg-dark text-light py-2" type="button" data-bs-toggle="collapse" data-bs-target="#paymentInstruction${index}">
                                    ${title}
                                </button>
                            </h2>
                            <div id="paymentInstruction${index}" class="accordion-collapse collapse ${index ? "" : "show"}" data-bs-parent="#paymentInstructionAccordion">
                                <div class="accordion-body small text-light">
                                    ${stepsHtml}
                                </div>
                            </div>
                        </div>`;
                }).join("")}
            </div>
        </div>`;
}

async function copyPaymentValue(value, button) {
    const text = String(value || "");
    if (!text) return;
    try {
        if (navigator.clipboard?.writeText) {
            await navigator.clipboard.writeText(text);
        } else {
            const input = document.createElement("textarea");
            input.value = text;
            input.style.position = "fixed";
            input.style.opacity = "0";
            document.body.appendChild(input);
            input.focus();
            input.select();
            document.execCommand("copy");
            input.remove();
        }
        if (button) {
            const original = button.textContent;
            button.textContent = "Tersalin";
            setTimeout(() => { button.textContent = original || "Salin"; }, 1200);
        }
    } catch (_) {
        Swal.fire("Gagal", "Kode belum bisa disalin otomatis.", "warning");
    }
}

function renderPaymentGuide(data = {}) {
    const paymentName = data.payment_name || data.payment_method || data.method || "Pembayaran";
    const paymentMethod = data.payment_method || data.method || "";
    const total = Number(data.total || data.amount || 0);
    const payCode = String(data.pay_code || "").trim();
    const qrUrl = /^data:image\/png;base64,[A-Za-z0-9+/]+=*$/.test(data.qr_url || "") ? data.qr_url : safeMediaUrl(data.qr_url);
    const qrString = String(data.qr_string || "").trim();
    const payUrl = safeHref(data.pay_url || data.invoice_url || "");
    const expiry = data.payment_expired_at || data.expired_time || data.expired_at;
    const deadline = paymentDeadline(expiry);
    if (deadline && deadline <= Date.now()) {
        return '<p class="text-warning">Batas bayar lewat. Jangan bayar lagi. Cek status pesanan.</p>';
    }
    const expiredAt = formatPaymentExpiry(expiry);
    const instructions = Array.isArray(data.payment_instructions) ? data.payment_instructions : [];

    const rows = [
        ["Metode", paymentName || paymentMethod || "-"],
        ["Biaya pembeli", data.payment_fee != null ? formatCurrency(Number(data.payment_fee)) : ""],
        ["Total", total ? formatCurrency(total) : ""],
        ["Batas Bayar", expiredAt],
    ].filter(([, value]) => value);

    const qrHtml = qrUrl ? `
        <div class="text-center mt-3">
            <img data-payment-qr referrerpolicy="no-referrer" src="${escapeHtml(qrUrl)}" alt="QRIS" style="width:240px;max-width:100%;border-radius:12px;background:#fff;padding:10px;">
        </div>` : "";

    const payCodeHtml = payCode ? `
        <div class="mt-3 text-start">
            <div class="small text-muted mb-1">${/VA$/i.test(paymentMethod) ? "Nomor virtual account" : "Kode pembayaran"}</div>
            <div class="d-flex gap-2 align-items-stretch">
                <code class="flex-grow-1 p-2 rounded bg-dark text-warning border border-warning-subtle" style="white-space:normal;word-break:break-all;">${escapeHtml(payCode)}</code>
                <button type="button" class="btn btn-sm btn-warning fw-bold" data-copy-payment-value="${escapeHtml(payCode)}">Salin</button>
            </div>
        </div>` : "";

    const qrStringHtml = qrString && !qrUrl ? `
        <div class="mt-3 text-start">
            <div class="small text-muted mb-1">QRIS Payload</div>
            <div class="d-flex gap-2 align-items-stretch">
                <code class="flex-grow-1 p-2 rounded bg-dark text-warning border border-warning-subtle" style="white-space:normal;word-break:break-all;">${escapeHtml(qrString)}</code>
                <button type="button" class="btn btn-sm btn-warning fw-bold" data-copy-payment-value="${escapeHtml(qrString)}">Salin</button>
            </div>
        </div>` : "";

    const payUrlHtml = payUrl && !qrHtml && !payCodeHtml && !qrStringHtml ? `
        <div class="mt-3">
            <a href="${escapeHtml(payUrl)}" target="_blank" rel="noopener" class="btn btn-outline-warning fw-bold w-100">Buka Aplikasi Pembayaran</a>
        </div>` : "";

    const rowsHtml = rows.map(([label, value]) => `
        <div class="d-flex justify-content-between gap-3 mb-1">
            <span style="color:#aeb7c4;">${escapeHtml(label)}</span>
            <strong class="text-end" style="color:#f6f7fb;">${escapeHtml(value)}</strong>
        </div>`).join("");

    const emptyHtml = !data.sandbox && !qrHtml && !payCodeHtml && !qrStringHtml && !payUrlHtml
        ? `<div class="alert alert-warning mt-3 mb-0">Detail pembayaran belum tersedia. Cek status beberapa saat lagi.</div>`
        : "";

    return `
        ${paymentTimer(expiry)}
        <div class="payment-guide mt-3 p-3 rounded border border-warning-subtle" style="background:rgba(255,255,255,0.03);">
            ${rowsHtml ? `<div class="small text-start">${rowsHtml}</div>` : ""}
            ${qrHtml}
            ${payCodeHtml}
            ${qrStringHtml}
            ${payUrlHtml}
            ${emptyHtml}
            ${renderPaymentInstructions(instructions)}
        </div>`;
}

window.copyPaymentValue = copyPaymentValue;

function getProviderData(provider) {
    return providerIndex[(provider || "").toLowerCase()] || null;
}

function productArtwork(data) {
    const fallback = safeMediaUrl(data?.fallback_image_url) || "/web/art/digital.svg";
    return {src: safeMediaUrl(data?.logo_url) || safeMediaUrl(data?.image_url) || fallback, fallback};
}

// Broken uploads must not leave a blank cover or trigger an infinite retry.
document.addEventListener("error", event => {
    const image = event.target;
    if (!image.matches?.("img[data-product-fallback]")) return;
    const fallback = image.dataset.productFallback;
    delete image.dataset.productFallback;
    if (image.getAttribute("src") !== fallback) image.src = fallback;
    else image.hidden = true;
}, true);

function categoryLabel(name) {
    return name === "Data" ? "Paket Data" : name === "ALL" ? "Semua" : name;
}

function searchCatalog(query) {
    const terms = query.trim().toLowerCase().split(/\s+/);
    const results = [];
    for (const {name: category, providers} of productCategories) {
        for (const provider of providers || []) {
            const name = provider.name.toLowerCase();
            const label = (name + " " + categoryLabel(category)).toLowerCase();
            const matches = text => terms.every(term => text.includes(term));
            if (!matches(label) && !provider.items?.some(item =>
                matches(label + " " + String(item.name || "").toLowerCase()))) continue;
            results.push({provider, category, rank: name.startsWith(terms[0]) ? 0 : 1});
        }
    }
    return results.sort((a,b) => a.rank - b.rank);
}

function renderFinder() {
    const dialog = document.getElementById("catalogDialog");
    if (!dialog?.open) return;
    const query = document.getElementById("productSearchInput").value.trim();
    const status = document.getElementById("finderStatus");
    const results = document.getElementById("finderResults");
    const matches = searchCatalog(query);
    status.textContent = catalogError ? "Katalog gagal dimuat. Muat ulang halaman." :
        !catalogReady ? "Memuat katalog…" : !matches.length ?
        (query ? "Produk belum ketemu. Coba nama game atau operator lain." : "Belum ada produk.") :
        query ? matches.length + " hasil · Pilih untuk melihat nominal" : "Semua kategori · Pilih produk untuk mulai";
    results.innerHTML = matches.slice(0, finderLimit).map(({provider, category}) => {
        const art = productArtwork(provider);
        const price = Number(provider.min_price);
        return `<button type="button" class="finder-item" data-provider-name="${escapeHtml(provider.name)}" data-product-category="${escapeHtml(category)}">
            <img src="${escapeHtml(art.src)}" data-product-fallback="${escapeHtml(art.fallback)}" loading="lazy" alt="">
            <span>${escapeHtml(provider.name)}<small>${escapeHtml(categoryLabel(category))} · ${Number(provider.product_count || provider.items?.length || 0)} pilihan${price > 0 ? " · Mulai " + formatCurrency(price) : ""}</small></span>
            <b aria-hidden="true">›</b></button>`;
    }).join("") + (matches.length > finderLimit ? '<button type="button" class="finder-more">Tampilkan lainnya</button>' : "");
}

function openFinder(query = "") {
    const dialog = document.getElementById("catalogDialog");
    const input = document.getElementById("productSearchInput");
    input.value = query;
    finderLimit = catalogPageSize;
    if (!dialog.open) dialog.showModal();
    renderFinder();
    document.getElementById("finderResults").scrollTop = 0;
    input.focus();
}

function bindCatalogSearch() {
    const dialog = document.getElementById("catalogDialog");
    const input = document.getElementById("productSearchInput");
    const results = document.getElementById("finderResults");
    document.getElementById("openFinder").addEventListener("click", event => {
        event.preventDefault();
        openFinder();
    });
    document.getElementById("closeFinder").onclick = () => dialog.close();
    dialog.addEventListener("click", event => {
        if (event.target !== dialog) return;
        const rect = dialog.getBoundingClientRect();
        if (event.clientX < rect.left || event.clientX > rect.right ||
            event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
    });
    input.addEventListener("input", () => {
        finderLimit = catalogPageSize;
        renderFinder();
        results.scrollTop = 0;
    });
    input.addEventListener("keydown", event => {
        if (event.key === "Enter" && !event.isComposing) results.querySelector(".finder-item")?.click();
    });
    results.addEventListener("click", event => {
        if (event.target.closest(".finder-more")) {
            const next = finderLimit;
            finderLimit += catalogPageSize;
            renderFinder();
            results.children[next]?.focus();
            return;
        }
        const item = event.target.closest(".finder-item");
        if (!item) return;
        dialog.close();
        openGameOrder(item.dataset.providerName, item.dataset.productCategory);
        document.getElementById("game-title").focus({preventScroll:true});
    });
}

function setCategoryFilter(categoryName) {
    catalogLimit = catalogPageSize;
    activeCategoryFilter = categoryName || "ALL";
    renderGameList();
}

window.setCategoryFilter = setCategoryFilter;

function renderCategoryFilters(categories) {
    const container = document.getElementById("categoryFilterBar");
    if (!container) return;
    const names = categories.map(category => category.name);
    const buttons = [...names.filter(n => n === "Games"), ...names.filter(n => n !== "Games"), "ALL"].map(name => {
        const active = activeCategoryFilter === name;
        return `<button type="button" class="category-filter-btn ${active ? "active" : ""}"
            data-category="${escapeHtml(name)}" aria-pressed="${active}">${escapeHtml(categoryLabel(name))}</button>`;
    });
    container.innerHTML = buttons.join("");
}

document.addEventListener("load", event => {
    const image = event.target;
    if (!image.matches?.(".poster-art > img")) return;
    image.parentElement.style.setProperty("--poster-bg", "url(" + JSON.stringify(image.currentSrc) + ")");
}, true);

function renderProviderCard(provider, category = provider.category) {
    const poster = category === "Games";
    const art = productArtwork(provider);
    const reasons = {
        Terlaris: "Penjualan sukses terbanyak di kategori ini dalam 30 hari",
        Trending: "Pertumbuhan penjualan tertinggi dibanding 7 hari sebelumnya",
        Populer: "Minat global tertinggi di antara game yang cocok di katalog",
        Baru: "Baru tersedia dalam 7 hari terakhir"
    };
    const label = provider.popularity_badge;
    const promo = provider.promo_badge ? `<span class="game-badge">${escapeHtml(provider.promo_badge)}</span>` : "";
    const badge = promo + (label && reasons[label] && label !== provider.promo_badge
        ? `<span class="game-badge" data-rank="${escapeHtml(label)}" title="${escapeHtml(reasons[label])}">${escapeHtml(label)}</span>` : "");
    const minPrice = provider.min_price !== null && provider.min_price !== undefined ? Number(provider.min_price || 0) : 0;
    const orderCount = Number(provider.order_count || 0);
    const itemCount = Number(provider.product_count || (provider.items || []).length || 0);
    return `
        <div class="col-6 col-md-4 col-lg-3">
            <button type="button" class="game-card" data-product-category="${escapeHtml(provider.category || "")}" data-provider-name="${escapeHtml(provider.name || "")}" aria-label="Pilih ${escapeHtml(provider.name || "Produk")}">
                ${poster ? '<span class="poster-art">' : ""}
                <img width="480" height="${poster ? 640 : 240}" loading="lazy" decoding="async" src="${escapeHtml(art.src)}" data-product-fallback="${escapeHtml(art.fallback)}" alt="">
                ${poster ? "</span>" : ""}
                ${badge ? `<span class="game-badges">${badge}</span>` : ""}
                <div class="game-title">${escapeHtml(provider.name || "Produk")}</div>
                <div class="game-card-meta">
                    <span>${minPrice ? `Mulai ${formatCurrency(minPrice)}` : "Lihat pilihan"}</span>
                    <span>${orderCount ? `${orderCount.toLocaleString("id-ID")} terjual · 30 hari` : `${itemCount} item`}</span>
                </div>
            </button>
        </div>`;
}

function renderGameList(append = false) {
    const container = document.getElementById("game-list");
    const more = document.getElementById("moreProducts");
    if (!append) {
        container.replaceChildren();
        renderCategoryFilters(productCategories);
    }
    let offset = 0;
    const start = append ? catalogLimit - catalogPageSize : 0;
    for (const category of productCategories) {
        if (activeCategoryFilter !== "ALL" && category.name !== activeCategoryFilter) continue;
        const providers = category.providers || [];
        const batch = providers.slice(Math.max(0, start - offset), Math.max(0, catalogLimit - offset));
        offset += providers.length;
        if (!batch.length) continue;
        let row = container.lastElementChild?.querySelector(".row");
        if (!row || row.dataset.group !== category.name) {
            container.insertAdjacentHTML("beforeend", `
                <div class="game-category-block">
                    <div class="d-flex justify-content-between align-items-center mb-3">
                        <h3 class="h5 mb-0 text-white">${escapeHtml(categoryLabel(category.name))}</h3>
                        <span class="badge rounded-pill text-bg-dark border border-warning-subtle">${providers.length} provider</span>
                    </div>
                    <div data-group="${escapeHtml(category.name)}" class="row g-3${category.name === "Games" ? " game-posters" : ""}"></div>
                </div>`);
            row = container.lastElementChild.querySelector(".row");
        }
        row.insertAdjacentHTML("beforeend", batch.map(provider => renderProviderCard(provider, category.name)).join(""));
    }
    if (!offset) container.innerHTML = '<div class="empty-storefront">Belum ada produk yang bisa dibeli.</div>';
    if (more) more.hidden = offset <= catalogLimit;
    if (append) container.querySelectorAll(".game-card")[start]?.focus({preventScroll:true});
}

function groupFlatCatalog(items) {
    const groups = new Map();
    for (const product of items) {
        const category = product.category || "Lainnya";
        const name = product.provider || "Lainnya";
        if (!groups.has(category)) groups.set(category, new Map());
        const brands = groups.get(category);
        if (!brands.has(name)) brands.set(name, {
            name, image_url:product.image_url, logo_url:product.logo_url, description:product.description,
            promo_badge:product.promo_badge, promo_title:product.promo_title, promo_text:product.promo_text,
            promo_url:product.promo_url, items:[], order_count:0, min_price:null
        });
        const provider = brands.get(name);
        provider.items.push(product);
        provider.order_count += Number(product.order_count || 0);
        provider.min_price = Math.min(provider.min_price ?? Infinity, Number(product.price || 0));
    }
    return Array.from(groups, ([name, brands]) => ({name, providers:[...brands.values()]}));
}

function describeProvider(name, category, delivery, postpaid, hasZone) {
    if (delivery === "pln") return ["Beli token listrik prabayar untuk meter PLN tujuan.", "Isi nomor meter atau ID pelanggan PLN. Cocokkan nama pelanggan sebelum membayar."];
    if (delivery === "wallet") return [`Isi saldo akun ${name} sesuai nominal pilihanmu.`, `Masukkan nomor HP yang terdaftar di ${name}. Cek kembali nomor penerima sebelum membayar.`];
    if (delivery === "voucher") return [`Beli voucher digital ${name}. Kode bisa dilihat di detail pesanan setelah berhasil.`, "Isi nomor HP penerima. Pilih voucher yang sesuai dengan wilayah dan jenis akunmu."];
    if (postpaid) return [`Periksa dan bayar tagihan ${name}.`, "Salin nomor pelanggan dari tagihan. Periksa nama dan jumlah tagihan sebelum membayar."];
    if (category === "Data") return [`Pilih paket internet ${name} sesuai kuota dan masa aktif yang kamu butuhkan.`, `Isi nomor ${name} yang akan menerima paket. Periksa ketentuan wilayah pada paket pilihanmu.`];
    if (category === "Pulsa") return [`Isi pulsa prabayar untuk nomor ${name}.`, `Ketik nomor HP ${name} tujuan mulai dari 08 tanpa spasi. Pastikan operatornya sesuai.`];
    if (hasZone) return [`Top up ${name} ke akun dan server yang kamu pilih.`, "Buka profil game. Jika tertulis 12345678 (1234), isi User ID dengan 12345678 dan Zone ID dengan 1234, tanpa tanda kurung."];
    if (category === "Games") {
        if (/^(call of duty:? mobile|codm)$/i.test(name)) return ["Isi CP Call of Duty Mobile ke akun tujuan.", "Buka profil game dan salin ID pemain. Pastikan ID dan wilayah akun sesuai sebelum membayar."];
        if (/free fire/i.test(name)) return ["Top up Diamond Free Fire untuk membeli item di dalam game.", "Buka profil Free Fire, salin UID di bawah nama pemain, lalu tempel ke kolom ID. Jangan isi dengan nickname."];
        if (/pubg/i.test(name)) return ["Isi UC PUBG Mobile untuk membeli item dan aksesori di dalam game.", "Buka profil PUBG Mobile dan salin Character ID berupa angka. Tempel ID pemain tujuan ke kolom di bawah."];
        if (/valorant/i.test(name)) return ["Isi VALORANT Points (VP) untuk membeli skin dan item di toko game.", "Masukkan Riot ID lengkap dengan tag, misalnya Pemain#ID1. Periksa kembali nama dan tag akun."];
        return [`Top up ${name} sesuai nominal yang tersedia.`, "Buka profil game dan salin ID akun tujuan ke kolom di bawah. Periksa kembali ID sebelum membayar."];
    }
    return [`Pilih produk ${name} dan periksa total sebelum membayar.`, "Isi ID akun atau nomor penerima sesuai produk pilihanmu."];
}

function renderDestination(item = null) {
    const provider = selectedProvider;
    const productCategory = selectedProviderData?.category;
    const inputContainer = document.getElementById("dynamic-input-container");
    const providerItems = selectedProviderData?.items || products.filter(p => p.provider === provider);
    const providerIsPostpaid = providerItems.length > 0 && providerItems.every((item) => String(item.product_type || "prepaid").toLowerCase() === "postpaid");
    const delivery = (item || providerItems[0])?.delivery;
    const gameTarget = (item || providerItems[0])?.game_target || "";
    if (item && inputContainer.dataset.gameTarget === gameTarget) return;
    inputContainer.dataset.gameTarget = gameTarget;
    document.getElementById("nickname-box").style.display = "none";
    document.getElementById("player-nickname").innerText = "";
    document.getElementById("player-nickname").dataset.name = "";
    clearTimeout(typingTimer);
    nicknameSequence++;
    if (!item && providerItems.some(p => (p.game_target || "") !== gameTarget)) {
        inputContainer.dataset.gameTarget = "pending";
        inputContainer.textContent = "Pilih nominal dulu untuk melihat kolom tujuan.";
        document.getElementById("game-meta").textContent = "Top up " + provider;
        document.getElementById("providerInstructions").textContent = "Format ID berbeda untuk tiap jenis produk.";
        return;
    }
    if (delivery) {
        const meter = delivery === "pln";
        const label = meter ? "Nomor meter / ID pelanggan PLN" : delivery === "wallet" ? "Nomor HP akun "+provider : "Nomor HP penerima";
        const hint = meter ? "Masukkan 11 atau 12 digit. Token tersedia di detail pesanan setelah berhasil."
            : delivery === "wallet" ? "Pastikan nomor ini terdaftar di dompet digital tujuan."
            : "Buka detail pesanan setelah berhasil untuk melihat kode voucher. Simpan kode untuk kamu sendiri.";
        inputContainer.innerHTML = `<div class="col-12"><label class="form-label-custom" for="user_id">${escapeHtml(label)}</label>
            <input type="tel" inputmode="numeric" id="user_id" class="form-control" maxlength="${meter?12:13}"
            placeholder="${meter?"Contoh 12345678901":"08xxxxxxxxxx"}" aria-describedby="delivery-hint">
            <small id="delivery-hint" class="d-block mt-2">${hint}</small></div>`;
    } else if (providerIsPostpaid) {
        inputContainer.innerHTML = `
            <div class="col-12"><label class="form-label-custom" for="user_id">Nomor pelanggan</label><input type="tel" inputmode="numeric" maxlength="30" id="user_id" class="form-control" placeholder="Masukkan nomor pelanggan" autocomplete="off"></div>
        `;
    } else if (selectedProviderData?.category === "Data") {
        document.getElementById("game-title").innerText = "Paket Data · " + provider;
        inputContainer.innerHTML = '<div class="col-12"><label class="form-label-custom" for="user_id">Nomor HP tujuan</label><input type="tel" inputmode="numeric" id="user_id" maxlength="13" class="form-control" placeholder="08xxxxxxxxxx"></div>';
    } else if (gameTarget === "uidserver") {
        inputContainer.innerHTML = `
            <div class="col-12 col-sm-6"><label class="form-label-custom" for="user_id">UID</label><input type="text" id="user_id" class="form-control" placeholder="Salin UID akun" autocomplete="off" autocapitalize="none" spellcheck="false" required></div>
            <div class="col-12 col-sm-6"><label class="form-label-custom" for="zone_id">Server</label><input type="text" id="zone_id" class="form-control" placeholder="Server karakter" autocomplete="off" autocapitalize="none" spellcheck="false" required></div>
        `;
    } else if (gameTarget === "serverjoin" || gameTarget === "zone" || (!gameTarget && (/^mobile legends(?::? bang bang)?$/i.test(provider) ||
               (selectedProviderData?.category === "Games" && /^(?:magic ?chess(?::? *go *go)?|mcgg)$/i.test(provider))))) {
        inputContainer.innerHTML = `
            <div class="col-7"><label class="form-label-custom" for="user_id">User ID</label><input type="text" inputmode="numeric" id="user_id" class="form-control" placeholder="12345678" autocomplete="off"></div>
            <div class="col-5"><label class="form-label-custom" for="zone_id">Zone ID</label><input type="text" inputmode="numeric" id="zone_id" class="form-control" placeholder="1234" autocomplete="off"></div>
        `;
    } else {
        inputContainer.innerHTML = `
            <div class="col-12"><label class="form-label-custom" for="user_id">ID akun atau nomor tujuan</label><input type="text" id="user_id" class="form-control" placeholder="Masukkan ID atau nomor" autocomplete="off"></div>
        `;
    }
    
    const hasZone = Boolean(inputContainer.querySelector("#zone_id"));
    let [description, instructions] = describeProvider(provider, productCategory, delivery, providerIsPostpaid, hasZone);
    if (gameTarget === "serverjoin") {
        inputContainer.querySelector("label[for=user_id]").textContent = "UID";
        inputContainer.querySelector("label[for=zone_id]").textContent = "ID server";
        instructions = "Salin UID dan ID server berupa angka dari profil karakter. Isi terpisah dan pertahankan angka nol di depan.";
    } else if (gameTarget === "uidserver") {
        description = "Top up " + provider + " ke karakter di server pilihanmu.";
        instructions = "Salin UID dan server karakter dari game ke kolom masing-masing. Jangan sertakan tanda kurung atau |. Cocokkan keduanya sebelum membayar.";
    } else if (gameTarget === "openid") {
        description = "Top up " + provider + " langsung ke akun tujuan.";
        instructions = "Salin Open ID dari akun game. Jangan gunakan nickname atau nomor HP.";
    } else if (gameTarget === "riot") {
        instructions = "Masukkan Riot ID lengkap dengan tag, misalnya Pemain#ID1.";
    } else if (gameTarget === "numeric" && /^(?:garena )?(?:aov|arena of valor|arena of valor \(aov\)|aov - arena of valor)$/i.test(provider)) {
        description = "Vouchers langsung masuk ke akun Arena of Valor.";
        instructions = "Buka profil Arena of Valor dan salin User ID berupa angka. Cek lagi ID tujuan sebelum bayar.";
    }
    document.getElementById("game-meta").textContent = description;
    document.getElementById("providerInstructions").textContent = instructions;
    const target = inputContainer.querySelector("#user_id");
    target.setAttribute("aria-describedby", delivery ? "providerInstructions delivery-hint" : "providerInstructions");
    if (hasZone) inputContainer.querySelector("#zone_id").setAttribute("aria-describedby", "providerInstructions");
    if (!delivery && !providerIsPostpaid && !hasZone && ["Games", "Pulsa"].includes(productCategory)) {
        const phone = productCategory === "Pulsa";
        const riot = gameTarget === "riot" || (!gameTarget && !phone && /valorant/i.test(provider));
        inputContainer.querySelector("label").textContent = phone ? "Nomor HP tujuan" : riot ? "Riot ID" : /pubg/i.test(provider) ? "Character ID" : "ID pemain";
        target.placeholder = phone ? "08xxxxxxxxxx" : riot ? "Pemain#ID1" : "Masukkan ID pemain";
        if (gameTarget === "openid") {
            inputContainer.querySelector("label").textContent = "Open ID";
            target.placeholder = "Masukkan Open ID";
        }
        if (phone || gameTarget === "numeric" || (!gameTarget && /free fire|pubg/i.test(provider))) target.inputMode = "numeric";
    }
}

function openGameOrder(provider, category) {
    if (!category && productCategories.filter(c => c.providers?.some(p =>
        p.name.toLowerCase() === provider.toLowerCase())).length > 1) {
        openFinder(provider);
        return;
    }
    invalidatePaymentQuote();
    selectedProvider = provider;
    selectedProviderData = category
        ? productCategories.find(c => c.name === category)?.providers.find(p => p.name === provider)
        : getProviderData(provider);
    if (!selectedProviderData) {
        openFinder(provider);
        return;
    }
    selectedSku = null;
    selectedItemName = null;
    selectedPrice = null;
    selectedProduct = null;
    pendingPostpaidOrder = null;
    window.selectedOriginalPrice = 0;
    appliedPromoCode = null;
    lastConfirmedQuoteKey = "";
    document.getElementById("game-title").innerText = provider;
    const gameLink = document.getElementById("game-link");
    if (gameLink) {
        const target = selectedProviderData.landing_path;
        gameLink.hidden = trialStore || !/^\/game\/[a-z0-9-]+$/.test(target || "");
        if (!gameLink.hidden) gameLink.href = target;
        else gameLink.removeAttribute("href");
    }
    const providerImage = document.getElementById("game-image");
    const art = productArtwork(selectedProviderData);
    providerImage.hidden = false;
    providerImage.alt = provider;
    providerImage.dataset.productFallback = art.fallback;
    providerImage.src = art.src;
    const productCategory = selectedProviderData?.category;
    providerImage.classList.toggle("poster-icon", productCategory === "Games");
    renderDestination();
    const homeView = document.getElementById("home-view");
    const orderView = document.getElementById("order-view");
    homeView.style.display = "none";
    homeView.classList.remove("active");
    orderView.style.display = "block";
    orderView.classList.add("active");
    const breadcrumb = document.getElementById("breadcrumb-game");
    if (breadcrumb) breadcrumb.textContent = provider;
    const promoInput = document.getElementById("promo_code");
    const retainedPromoCode = normalizeVoucherCode(promoInput?.value);
    if (promoInput && retainedPromoCode) promoInput.value = retainedPromoCode;
    const feedback = document.getElementById("promo_code_feedback");
    if (feedback) feedback.innerText = retainedPromoCode ? "Pilih nominal untuk memvalidasi ulang promo." : "";
    window.scrollTo(0, 0);
    renderNominals(provider);
    updateCheckoutSummary();
}

function resetCheckoutState() {
    invalidatePaymentQuote();
    selectedProvider = null;
    selectedProviderData = null;
    selectedSku = null;
    selectedItemName = null;
    selectedPrice = null;
    selectedProduct = null;
    pendingPostpaidOrder = null;
    appliedPromoCode = null;
    lastConfirmedQuoteKey = "";
    updateCheckoutSummary();
}

window.resetCheckoutState = resetCheckoutState;

function showHome() {
    const game = document.querySelector('meta[name="lx-game"]');
    if (game) {
        game.remove();
        history.replaceState(null, "", "/");
        document.querySelector(".hero-title").textContent = "Mau top up";
        document.querySelector(".hero-title-accent").textContent = "apa hari ini?";
        document.querySelector(".hero-desc").textContent = "Pilih produk, cek total harga, lalu pantau pesananmu di sini.";
        document.title = "LIXAFA | Top Up Game, Pulsa dan Produk Digital";
        document.querySelector('link[rel="canonical"]').href = "/";
    }
    document.getElementById("order-view").classList.remove("active");
    document.getElementById("home-view").classList.add("active");
    if (typeof setActiveNavSection === "function") setActiveNavSection("home");
    document.getElementById("order-view").style.display = "none";
    document.getElementById("home-view").style.display = "block";
    resetCheckoutState();
    window.scrollTo(0, 0);
}

function renderNominals(provider) {
    const grid = document.getElementById("nominal-grid");
    grid.innerHTML = "";
    const items = selectedProviderData?.items || products.filter(p => p.provider === provider);
    if (!items.length) {
        grid.innerHTML = `<div class="col-12"><div class="empty-storefront">Nominal belum tersedia untuk provider ini.</div></div>`;
        return;
    }
    grid.innerHTML = items.map(p => {
        const productType = String(p.product_type || "prepaid").toLowerCase();
        const isPostpaid = productType === "postpaid";
        const providerAvailable = p.buyer_product_status !== false && p.seller_product_status !== false;
        const hasStock = isPostpaid || p.unlimited_stock || p.stock === null || p.stock === undefined || Number(p.stock || 0) > 0;
        const disabled = p.temporarily_unavailable || !providerAvailable || !hasStock;
        const effectivePrice = Number(p.price || 0);
        const originalPrice = Number(p.original_price || p.price || 0);
        const hasDiscount = originalPrice > effectivePrice;
        const promoBadge = p.promo_applied?.badge || (p.promo_applied?.internal_code?.startsWith("benefit:") ? p.promo_applied.title : p.promo_badge) || "";
        const orderCount = Number(p.order_count || 0);
        return `
            <div class="col-6 col-md-4">
                <button type="button" class="nominal-card ${disabled ? "opacity-50" : ""}" data-sku="${escapeHtml(p.sku || "")}"
                    aria-pressed="false" aria-label="${escapeHtml(`${p.name || "Nominal"}, ${isPostpaid ? "cek tagihan" : formatCurrency(effectivePrice)}`)}"
                    ${disabled ? "disabled aria-disabled=\"true\"" : ""}>
                    <div class="name">${escapeHtml(p.name)}</div>
                    ${hasDiscount ? `<div class="small text-decoration-line-through fw-semibold" style="color:#ff4d4f;">Rp ${originalPrice.toLocaleString('id-ID')}</div>` : ""}
                    <div class="price">${isPostpaid ? "Cek tagihan" : `Rp ${effectivePrice.toLocaleString('id-ID')}`}</div>
                    ${isPostpaid ? `<div class="small text-warning fw-semibold mt-1">Pascabayar</div>` : ""}
                    ${disabled ? `<div class="small text-danger fw-semibold mt-1">${p.temporarily_unavailable ? "Sementara tidak tersedia" : providerAvailable ? "Stok habis" : "Provider gangguan"}</div>` : ""}
                    ${hasDiscount && promoBadge ? `<div class="small text-warning fw-semibold mt-1">${escapeHtml(promoBadge)}</div>` : ""}
                    ${orderCount ? `<div class="small text-muted mt-1">${orderCount.toLocaleString("id-ID")} terjual · 30 hari</div>` : ""}
                </button>
            </div>`;
    }).join("");
}

function selectSku(sku, name, price, originalPrice, element) {
    const transition = selectionPromoTransition(document.getElementById("promo_code")?.value, appliedPromoCode);
    invalidatePaymentQuote();
    selectedSku = normalizeCheckoutSku(sku);
    selectedItemName = name;
    selectedPrice = price;
    selectedProduct = findCheckoutProduct(selectedSku);
    if (selectedProduct && selectedProviderData?.category === "Games") renderDestination(selectedProduct);
    pendingPostpaidOrder = null;
    lastConfirmedQuoteKey = "";
    window.selectedOriginalPrice = originalPrice;
    document.querySelectorAll(".nominal-card").forEach((el) => {
        el.classList.remove("active");
        el.setAttribute("aria-pressed", "false");
    });
    element.classList.add("active");
    element.setAttribute("aria-pressed", "true");

    appliedPromoCode = null;
    const feedback = document.getElementById("promo_code_feedback");
    if (feedback) {
        feedback.innerText = transition.shouldRevalidate ? "Tunggu perhitungan harga selesai" : "";
        feedback.style.color = "var(--muted)";
    }
    updateCheckoutSummary({ refresh: false });
    scheduleBaseQuoteThenPromoRevalidation(transition.revalidateCode);
}

function restoreSelectedSkuPricing() {
    if (!selectedSku) {
        selectedPrice = null;
        window.selectedOriginalPrice = 0;
        return;
    }
    const catalogPrice = numberOrFallback(selectedProduct?.price, selectedPrice || 0);
    const catalogOriginalPrice = numberOrFallback(selectedProduct?.original_price, catalogPrice);
    selectedPrice = catalogPrice;
    window.selectedOriginalPrice = catalogOriginalPrice;
}

function getCheckoutQuoteContext(promoCode = appliedPromoCode) {
    const uid = String(document.getElementById("user_id")?.value || "").trim();
    const zoneId = String(document.getElementById("zone_id")?.value || "").trim();
    const phone = String(document.getElementById("wa_pembeli")?.value || "").trim();
    const method = normalizePaymentCode(document.getElementById("method")?.value);
    const normalizedPromoCode = normalizeVoucherCode(promoCode);
    const normalizedSku = normalizeCheckoutSku(selectedSku);
    const targetId = selectedProduct?.game_target === "uidserver"
        ? (uid && zoneId ? uid + "|" + zoneId : "")
        : uid + zoneId;
    const key = JSON.stringify([
        normalizedSku,
        method,
        normalizedPromoCode,
        phone,
        uid,
        zoneId,
        String(currentCustomer?.id || ""),
    ]);
    return {
        key,
        sku: normalizedSku,
        method,
        promoCode: normalizedPromoCode,
        phone,
        uid,
        zoneId,
        targetId,
    };
}

function getCurrentCheckoutQuote(promoCode = appliedPromoCode) {
    const context = getCheckoutQuoteContext(promoCode);
    return currentPaymentQuote?.key === context.key ? currentPaymentQuote : null;
}

function setPromoFeedback(message = "", color = "var(--muted)", source = "promo") {
    const feedback = document.getElementById("promo_code_feedback");
    if (!feedback) return;
    feedback.textContent = message;
    feedback.style.color = color;
    if (feedback.dataset) feedback.dataset.source = source;
}

function syncCheckoutControls({ updateFeedback = true } = {}) {
    const method = normalizePaymentCode(document.getElementById("method")?.value);
    const phone = String(document.getElementById("wa_pembeli")?.value || "").trim();
    const context = getCheckoutQuoteContext();
    const quoteReady = Boolean(currentPaymentQuote?.key === context.key);
    const state = deriveCheckoutControlState({
        sku: selectedSku,
        method,
        phone,
        loading: Boolean(paymentQuoteLoadingKey),
        scheduled: paymentQuoteRefreshScheduled,
        quoteReady,
        quoteError: paymentQuoteError,
        applying: promoApplyInFlight,
    });
    const applyButton = document.getElementById("applyPromoButton");
    if (applyButton) {
        applyButton.disabled = state.disabled;
        applyButton.setAttribute("aria-disabled", state.disabled ? "true" : "false");
    }
    const retryButton = document.getElementById("retryQuoteButton");
    if (retryButton) {
        const showRetry = Boolean(paymentQuoteError) && !state.missingSku && !state.missingMethod && !state.busy;
        retryButton.hidden = !showRetry;
        retryButton.disabled = !showRetry;
    }

    if (updateFeedback) {
        const feedback = document.getElementById("promo_code_feedback");
        const currentSource = feedback?.dataset?.source || "";
        if (state.message && (state.busy || state.missingSku || state.missingMethod || state.missingPhone || paymentQuoteError || !quoteReady)) {
            const color = paymentQuoteError ? "#ff4d4f" : (promoApplyInFlight ? "var(--gold-light)" : "var(--muted)");
            setPromoFeedback(state.message, color, "quote-state");
        } else if (feedback && currentSource === "quote-state") {
            setPromoFeedback("", "var(--muted)", "");
        }
    }
    return state;
}

function invalidatePaymentQuote({ abort = true, clearError = true, cancelRevalidation = true } = {}) {
    if (paymentQuoteRefreshTimer) {
        clearTimeout(paymentQuoteRefreshTimer);
        paymentQuoteRefreshTimer = null;
    }
    paymentQuoteRefreshScheduled = false;
    if (abort && paymentQuoteAbortController) paymentQuoteAbortController.abort();
    paymentQuoteAbortController = null;
    paymentQuoteRequestPromise = null;
    paymentQuoteLoadingKey = "";
    currentPaymentQuote = null;
    if (clearError) paymentQuoteError = "";
    if (cancelRevalidation) {
        promoRevalidationSequence += 1;
        promoRevalidationInFlight = false;
        promoApplySequence += 1;
        promoApplyInFlight = false;
    }
    lastConfirmedQuoteKey = "";
    paymentQuoteRequestSequence += 1;
    syncCheckoutControls();
}

function firstFiniteNumber(values, fallback = 0) {
    for (const value of values) {
        if (value === null || value === undefined || value === "") continue;
        const numeric = Number(value);
        if (Number.isFinite(numeric)) return numeric;
    }
    return Number(fallback || 0);
}

function quoteErrorMessage(data, fallback) {
    return structuredQuoteError(data, fallback).message;
}

async function readResponseJson(response) {
    const raw = await response.text();
    if (!raw) return {};
    try {
        return JSON.parse(raw);
    } catch (_) {
        return { detail: "Respons pembayaran tidak terbaca. Periksa status sebelum mengulang." };
    }
}

function checkoutQuoteError(response, data, fallback) {
    const structured = structuredQuoteError(data, fallback);
    const error = new Error(structured.message);
    error.status = Number(response?.status || 0);
    error.payload = data;
    error.reasonCode = structured.reasonCode;
    return error;
}

function canUseLegacyQuoteFallback(error) {
    return !error?.status || [404, 405, 415, 422, 500, 501, 502, 503, 504].includes(Number(error.status));
}

async function requestCheckoutQuote(context, signal) {
    const payload = buildCheckoutQuotePayload(context);
    const headers = buildCheckoutQuoteHeaders(customerToken);
    let fallbackError = null;

    try {
        const response = await shopRequest("/api/promos/quote", {
            method: "POST",
            headers,
            body: JSON.stringify(payload),
            signal,
        });
        const data = await readResponseJson(response);
        if (response.ok && data.success !== false && data.valid !== false) {
            return { data, source: "promo_quote" };
        }
        const error = checkoutQuoteError(response, data, "Quote promo tidak tersedia.");
        if (!canUseLegacyQuoteFallback(error)) throw error;
        fallbackError = error;
    } catch (error) {
        if (error.name === "AbortError") throw error;
        if (!canUseLegacyQuoteFallback(error)) throw error;
        fallbackError = error;
    }

    try {
        const params = new URLSearchParams({ sku: context.sku, method: context.method });
        if (context.promoCode) params.set("promo_code", context.promoCode);
        if (context.phone) params.set("phone", context.phone);
        if (context.targetId) params.set("target_id", context.targetId);
        const legacyHeaders = {};
        if (customerToken) legacyHeaders["customer-token"] = customerToken;
        const response = await shopRequest(`/api/payment/quote?${params.toString()}`, { headers: legacyHeaders, signal });
        const data = await readResponseJson(response);
        if (response.ok && data.success !== false) return { data, source: "payment_quote" };
        const error = checkoutQuoteError(response, data, "Quote pembayaran tidak tersedia.");
        if (!canUseLegacyQuoteFallback(error)) throw error;
        fallbackError = error;
    } catch (error) {
        if (error.name === "AbortError") throw error;
        if (!canUseLegacyQuoteFallback(error)) throw error;
        fallbackError = error;
    }

    throw fallbackError || new Error("Total pembayaran belum tersedia dari server. Silakan coba lagi beberapa saat lagi.");
}

function promoListFromQuote(data = {}) {
    const product = data.product || {};
    const candidates = [
        ...(Array.isArray(data.promos_applied) ? data.promos_applied : []),
        ...(Array.isArray(data.applied_promos) ? data.applied_promos : []),
        ...(Array.isArray(product.promos_applied) ? product.promos_applied : []),
        ...(data.promo ? [data.promo] : []),
        ...(data.promo_applied ? [data.promo_applied] : []),
        ...(product.promo_applied ? [product.promo_applied] : []),
    ].filter((item) => item && typeof item === "object");
    const seen = new Set();
    return candidates.filter((promo) => {
        const key = String(promo.id || promo.code || promo.title || promo.badge || JSON.stringify(promo));
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
    });
}

function normalizeCheckoutQuote(rawData, context, source) {
    const data = rawData?.quote || rawData?.data || rawData || {};
    const product = data.product || {};
    const fallbackFinal = Number(selectedPrice || 0);
    const explicitDiscount = firstFiniteNumber([
        data.discount_amount,
        data.discount,
        data.pricing?.discount_amount,
    ], 0);
    let baseAmount = firstFiniteNumber([
        data.base_amount,
        data.final_amount,
        data.final_price,
        data.discounted_subtotal,
        data.pricing?.final_amount,
        product.price,
    ], fallbackFinal);
    let originalAmount = firstFiniteNumber([
        data.subtotal,
        data.original_amount,
        data.original_price,
        data.pricing?.subtotal,
        product.original_price,
        window.selectedOriginalPrice,
    ], Math.max(baseAmount, fallbackFinal));
    if (!Number.isFinite(baseAmount)) baseAmount = fallbackFinal;
    if (!Number.isFinite(originalAmount) || originalAmount < baseAmount) originalAmount = baseAmount;
    const discountAmount = Math.max(0, explicitDiscount || (originalAmount - baseAmount));
    if (!data.base_amount && !data.final_amount && !data.final_price && discountAmount > 0) {
        baseAmount = Math.max(0, originalAmount - discountAmount);
    }
    const paymentFee = Math.max(0, firstFiniteNumber([
        data.payment_fee,
        data.admin_fee,
        data.fee,
        data.pricing?.payment_fee,
    ], 0));
    const total = Math.max(0, firstFiniteNumber([
        data.total,
        data.total_amount,
        data.payable_amount,
        data.pricing?.total,
    ], baseAmount + paymentFee));
    const promos = promoListFromQuote(data);
    return {
        ...data,
        key: context.key,
        source,
        base_amount: baseAmount,
        original_amount: originalAmount,
        discount_amount: discountAmount,
        payment_fee: paymentFee,
        total,
        promos_applied: promos,
        promo_applied: promos[promos.length - 1] || null,
    };
}

function promoLabelForQuote(quote, fallbackProduct = selectedProduct) {
    const promos = quote
        ? (Array.isArray(quote.promos_applied) ? quote.promos_applied : [])
        : promoListFromQuote({ product: fallbackProduct || {} });
    const labels = promos.map((promo) => promo.title || promo.badge || (promo.code ? `Kode ${promo.code}` : ""))
        .map((label) => String(label || "").trim())
        .filter(Boolean);
    if (labels.length) return [...new Set(labels)].join(" + ");
    if (quote?.discount_amount > 0) return appliedPromoCode ? `Kode ${appliedPromoCode}` : "Promo otomatis";
    if (appliedPromoCode && !quote) return `Kode ${appliedPromoCode} (memvalidasi)`;
    return "-";
}

async function refreshPaymentQuote({ force = false, promoCode, commitPromo = false, throwOnError = false } = {}) {
    if (!selectedSku || isSelectedPostpaid()) return null;
    const resolvedPromoCode = normalizeVoucherCode(promoCode === undefined ? appliedPromoCode : promoCode);
    const context = getCheckoutQuoteContext(resolvedPromoCode);
    if (!context.sku || !context.method) {
        const error = new Error("Konteks produk atau metode pembayaran belum siap.");
        error.reasonCode = "INVALID_TRANSACTION_CONTEXT";
        if (!context.promoCode) paymentQuoteError = error.message;
        updateCheckoutSummary({ refresh: false });
        syncCheckoutControls();
        if (throwOnError) throw error;
        return null;
    }
    if (!force && currentPaymentQuote?.key === context.key) return currentPaymentQuote;
    if (paymentQuoteLoadingKey === context.key && paymentQuoteRequestPromise) return paymentQuoteRequestPromise;

    if (paymentQuoteAbortController) paymentQuoteAbortController.abort();
    const controller = new AbortController();
    paymentQuoteAbortController = controller;
    const requestSequence = ++paymentQuoteRequestSequence;
    paymentQuoteLoadingKey = context.key;
    paymentQuoteRefreshScheduled = false;
    if (!context.promoCode) paymentQuoteError = "";
    const statusNode = document.getElementById("summary_status_label");
    if (statusNode) statusNode.textContent = "Menghitung...";
    syncCheckoutControls();

    const requestPromise = (async () => {
        try {
            const result = await requestCheckoutQuote(context, controller.signal);
            if (!isQuoteResponseCurrent(
                requestSequence,
                paymentQuoteRequestSequence,
                context.key,
                getCheckoutQuoteContext(resolvedPromoCode).key,
            )) return null;
            if (!hasAuthoritativeQuoteTotals(result.data)) {
                const error = new Error("Quote server belum memuat biaya dan total final. Silakan coba lagi.");
                error.reasonCode = "QUOTE_NOT_READY";
                throw error;
            }
            const quote = normalizeCheckoutQuote(result.data, context, result.source);
            if (commitPromo) appliedPromoCode = normalizeVoucherCode(context.promoCode);
            currentPaymentQuote = quote;
            paymentQuoteError = "";
            return quote;
        } catch (error) {
            if (error.name === "AbortError" || requestSequence !== paymentQuoteRequestSequence) return null;
            console.error("Gagal mengambil quote pembayaran:", error);
            if (!context.promoCode) {
                paymentQuoteError = error.message || "Gagal menghitung total pembayaran.";
                if (currentPaymentQuote?.key === context.key) currentPaymentQuote = null;
            }
            if (throwOnError) throw error;
            return null;
        } finally {
            if (requestSequence === paymentQuoteRequestSequence) {
                paymentQuoteLoadingKey = "";
                paymentQuoteAbortController = null;
                paymentQuoteRequestPromise = null;
                updateCheckoutSummary({ refresh: false });
                syncCheckoutControls();
            }
        }
    })();
    paymentQuoteRequestPromise = requestPromise;
    return requestPromise;
}

function schedulePaymentQuoteRefresh(delay = 180) {
    return scheduleBaseQuoteThenPromoRevalidation("", delay);
}

function scheduleBaseQuoteThenPromoRevalidation(promoCode = "", delay = 180) {
    if (!selectedSku || isSelectedPostpaid()) return;
    if (paymentQuoteRefreshTimer) clearTimeout(paymentQuoteRefreshTimer);
    const normalizedCode = normalizeVoucherCode(promoCode);
    paymentQuoteError = "";
    paymentQuoteRefreshScheduled = true;
    updateCheckoutSummary({ refresh: false });
    if (!normalizePaymentCode(document.getElementById("method")?.value)) {
        paymentQuoteRefreshScheduled = false;
        syncCheckoutControls();
        return;
    }
    paymentQuoteRefreshScheduled = true;
    const revalidationSequence = ++promoRevalidationSequence;
    promoRevalidationInFlight = Boolean(normalizedCode);
    syncCheckoutControls();
    paymentQuoteRefreshTimer = setTimeout(async () => {
        paymentQuoteRefreshTimer = null;
        paymentQuoteRefreshScheduled = false;
        const baseContextKey = getCheckoutQuoteContext(null).key;
        const baseQuote = await refreshPaymentQuote({ force: true, promoCode: null });
        if (revalidationSequence !== promoRevalidationSequence || !baseQuote || baseQuote.key !== baseContextKey) {
            if (revalidationSequence === promoRevalidationSequence) promoRevalidationInFlight = false;
            syncCheckoutControls();
            return;
        }
        if (!normalizedCode) {
            promoRevalidationInFlight = false;
            syncCheckoutControls();
            return;
        }
        const typedCode = normalizeVoucherCode(document.getElementById("promo_code")?.value);
        if (typedCode !== normalizedCode) {
            promoRevalidationInFlight = false;
            syncCheckoutControls();
            return;
        }
        if (!isValidCheckoutPhone(document.getElementById("wa_pembeli")?.value)) {
            promoRevalidationInFlight = false;
            setPromoFeedback("Masukkan nomor WhatsApp yang valid sebelum apply promo.", "#ff4d4f", "quote-state");
            syncCheckoutControls({ updateFeedback: false });
            return;
        }
        try {
            const quote = await refreshPaymentQuote({
                force: true,
                promoCode: normalizedCode,
                commitPromo: true,
                throwOnError: true,
            });
            if (revalidationSequence !== promoRevalidationSequence || !quote) return;
            setPromoFeedback(`Promo aktif. Hemat ${formatCurrency(quote.discount_amount)}.`, "#3CB371", "promo");
        } catch (error) {
            if (revalidationSequence !== promoRevalidationSequence || error.name === "AbortError") return;
            appliedPromoCode = null;
            restoreSelectedSkuPricing();
            setPromoFeedback(error.message || "Gagal memvalidasi kode promo.", "#ff4d4f", "promo");
        } finally {
            if (revalidationSequence === promoRevalidationSequence) {
                promoRevalidationInFlight = false;
                updateCheckoutSummary({ refresh: false });
                syncCheckoutControls({ updateFeedback: false });
            }
        }
    }, delay);
}

async function retryCheckoutQuote() {
    if (!selectedSku || !normalizePaymentCode(document.getElementById("method")?.value)) return;
    paymentQuoteError = "";
    const transition = selectionPromoTransition(document.getElementById("promo_code")?.value, appliedPromoCode);
    appliedPromoCode = null;
    restoreSelectedSkuPricing();
    scheduleBaseQuoteThenPromoRevalidation(transition.revalidateCode, 0);
}

async function ensureFreshPaymentQuote() {
    const context = getCheckoutQuoteContext();
    if (currentPaymentQuote?.key === context.key) return currentPaymentQuote;
    const quote = await refreshPaymentQuote({ force: true, throwOnError: true });
    if (!quote || quote.key !== getCheckoutQuoteContext().key) {
        throw new Error("Harga berubah saat diperiksa. Silakan coba lagi.");
    }
    return quote;
}

window.applyPromoCode = async function() {
    const promoCodeInput = document.getElementById("promo_code");
    const code = normalizeVoucherCode(promoCodeInput?.value);
    if (promoApplyInFlight) return;
    const controlState = syncCheckoutControls({ updateFeedback: false });
    if (controlState.disabled) {
        const color = paymentQuoteError || controlState.missingSku || controlState.missingMethod || controlState.missingPhone
            ? "#ff4d4f"
            : "var(--muted)";
        setPromoFeedback(controlState.message || "Tunggu perhitungan harga selesai", color, "quote-state");
        return;
    }

    if (!code) {
        appliedPromoCode = null;
        invalidatePaymentQuote();
        restoreSelectedSkuPricing();
        setPromoFeedback("", "var(--muted)", "");
        updateCheckoutSummary({ refresh: false });
        schedulePaymentQuoteRefresh(0);
        return;
    }

    if (promoCodeInput) promoCodeInput.value = code;
    const applySequence = ++promoApplySequence;
    promoApplyInFlight = true;
    promoRevalidationSequence += 1;
    promoRevalidationInFlight = false;
    setPromoFeedback("Memvalidasi promo dan menghitung total...", "var(--gold-light)", "promo");
    syncCheckoutControls({ updateFeedback: false });
    appliedPromoCode = null;
    restoreSelectedSkuPricing();

    try {
        const quote = await refreshPaymentQuote({ force: true, promoCode: code, commitPromo: true, throwOnError: true });
        if (applySequence !== promoApplySequence || !quote) return;
        updateCheckoutSummary({ refresh: false });
        setPromoFeedback(`Promo aktif. Hemat ${formatCurrency(quote.discount_amount)}.`, "#3CB371", "promo");
    } catch (error) {
        if (applySequence !== promoApplySequence || error.name === "AbortError") return;
        appliedPromoCode = null;
        restoreSelectedSkuPricing();
        updateCheckoutSummary({ refresh: false });
        setPromoFeedback(error.message || "Gagal memvalidasi kode promo.", "#ff4d4f", "promo");
    } finally {
        if (applySequence === promoApplySequence) {
            promoApplyInFlight = false;
            syncCheckoutControls({ updateFeedback: false });
        }
    }
}

function selectPayment(method, element) {
    const transition = paymentMethodPromoTransition(
        method || "QRIS",
        document.getElementById("promo_code")?.value,
        appliedPromoCode,
    );
    const methodInput = document.getElementById("method");
    if (methodInput) methodInput.value = transition.method;
    document.querySelectorAll(".payment-option-txn[data-payment-method]").forEach((node) => {
        node.classList.remove("active");
        node.setAttribute("aria-pressed", "false");
    });
    if (element) {
        element.classList.add("active");
        element.setAttribute("aria-pressed", "true");
    }
    pendingPostpaidOrder = null;
    appliedPromoCode = null;
    restoreSelectedSkuPricing();
    invalidatePaymentQuote();
    updateCheckoutSummary({ refresh: false });
    scheduleBaseQuoteThenPromoRevalidation(transition.revalidateCode);
}

let typingTimer;
let nicknameSequence = 0;
function cekNicknameOtomatis() {
    clearTimeout(typingTimer);
    const sequence = ++nicknameSequence;
    const box = document.getElementById("nickname-box");
    const name = document.getElementById("player-nickname");
    const { uid, zoneId } = getCheckoutQuoteContext();
    name.dataset.name = "";
    box.style.display = "none";
    if (document.getElementById("dynamic-input-container")?.dataset.gameTarget === "uidserver") return;
    if (!checkoutEnabled || selectedProviderData?.items?.[0]?.delivery || selectedProviderData?.items?.[0]?.product_type === "postpaid" || isSelectedPostpaid() || uid.length < 3 || (document.getElementById("zone_id") && !zoneId)) return;
    box.style.display = "flex";
    name.textContent = "Memeriksa tujuan…";
    typingTimer = setTimeout(async () => {
        let verifiedName = "";
        try {
            const res = await shopRequest("/check-nickname", {
                method: "POST", headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ game_code: selectedProvider, user_id: uid, zone_id: zoneId })
            });
            const data = await res.json();
            if (res.ok && data.verified === true) verifiedName = data.nickname || "";
        } catch {
            // Never infer a verified name from an ID or failed lookup.
        }
        if (sequence !== nicknameSequence) return;
        name.dataset.name = verifiedName;
        name.textContent = verifiedName || "Nama belum bisa diverifikasi. Periksa lagi nomor atau ID tujuan.";
    }, 600);
}

function calculatePaymentFee(basePrice, method) {
    const price = Number(basePrice || 0);
    const normalizedMethod = normalizePaymentCode(method);
    const quoteKey = getCheckoutQuoteContext().key;
    if (currentPaymentQuote?.key === quoteKey) {
        return Number(currentPaymentQuote.payment_fee || 0);
    }
    if (price <= 0 || normalizedMethod === "FREE_PROMO") return 0;
    if (normalizedMethod === "WALLET") return 0;
    return 0;
}

function updateCheckoutSummary({ refresh = true } = {}) {
    renderPaymentChannels();
    const method = normalizePaymentCode(document.getElementById("method")?.value);
    const context = getCheckoutQuoteContext();
    const quote = currentPaymentQuote?.key === context.key ? currentPaymentQuote : null;
    const finalPrice = Number(quote?.base_amount ?? selectedPrice ?? 0);
    const fallbackOriginal = numberOrFallback(window.selectedOriginalPrice, selectedPrice || 0);
    const originalPrice = Math.max(finalPrice, Number(quote?.original_amount ?? fallbackOriginal));
    const discountAmount = Math.max(0, Number(quote?.discount_amount ?? (originalPrice - finalPrice)));
    const adminFee = quote ? Number(quote.payment_fee || 0) : 0;
    const totalPrice = quote ? Number(quote.total || 0) : 0;
    const isLoading = Boolean(paymentQuoteLoadingKey) || paymentQuoteRefreshScheduled;
    const statusLabel = !selectedSku
        ? "Belum lengkap"
        : (!method
            ? "Pilih pembayaran"
            : (paymentQuoteError
                ? "Gagal menghitung"
                : (isLoading ? "Menghitung..." : (quote ? "Harga tersedia" : "Belum dihitung"))));
    const freeCheckout = shouldUseFreeCheckout(quote);
    const pending = isLoading ? "Menghitung…" : "—";
    const values = {
        summary_status_label: statusLabel,
        summary_provider: selectedProvider || "-",
        summary_item: selectedItemName || "Pilih nominal",
        summary_method: paymentMethodDisplay(freeCheckout ? "FREE_PROMO" : method),
        summary_base_price: selectedSku && !isSelectedPostpaid() ? formatCurrency(originalPrice) : pending,
        summary_discount: discountAmount > 0 ? `- ${formatCurrency(discountAmount)}` : formatCurrency(0),
        summary_fee: quote ? formatCurrency(adminFee) : pending,
        summary_promo: promoLabelForQuote(quote),
        summary_total: quote ? formatCurrency(totalPrice) : pending,
    };
    Object.entries(values).forEach(([id, value]) => {
        const node = document.getElementById(id);
        if (node) node.textContent = value;
    });
    syncCheckoutControls();
    if (refresh && selectedSku && method && !quote && !isLoading && !paymentQuoteError && !isSelectedPostpaid()) {
        schedulePaymentQuoteRefresh();
    }
}

window.updateCheckoutSummary = updateCheckoutSummary;

function isSelectedPostpaid() {
    return String(selectedProduct?.product_type || "prepaid").toLowerCase() === "postpaid";
}

async function preparePostpaidOrder(accountId, method) {
    const key = getCheckoutQuoteContext().key;
    pendingPostpaidOrder = null;
    const waPembeli = document.getElementById("wa_pembeli")?.value || "";
    if (!waPembeli) throw new Error("Nomor WhatsApp wajib diisi.");
    const headers = { "Content-Type": "application/json" };
    if (customerToken) headers["customer-token"] = customerToken;
    const res = await shopRequest("/api/postpaid/inquiry", {
        method: "POST",
        headers,
        body: JSON.stringify({
            phone: waPembeli,
            preview_only: true,
            customer_no: accountId,
            sku: selectedSku,
            method,
            promo_code: appliedPromoCode
        })
    });
    const data = await res.json();
    if (!res.ok || !data.preview_only) throw new Error(quoteErrorMessage(data, "Cek tagihan gagal."));
    if (key !== getCheckoutQuoteContext().key) throw new Error("Data berubah. Cek tagihan kembali.");
    pendingPostpaidOrder = { ...data, key, sku: selectedSku, customer_no: accountId, method };
    renderPaymentChannels();
    if (!pendingPostpaidOrder) throw new Error("Pilih metode yang sesuai dengan nominal tagihan.");
    return pendingPostpaidOrder;
}

async function validasiSebelumBeli() {
    if (!checkoutEnabled) return Swal.fire("Pembelian ditutup", "Silakan coba lagi nanti.", "info");
    const continueButton = document.getElementById("continuePaymentButton");
    // 1. Cek dulu apakah pembeli udah milih produk
    if (!selectedSku) {
        Swal.fire("Pilih Produk", "Pilih nominal top up terlebih dahulu.", "warning");
        return;
    }

    // 2. Ambil Data ID Game
    const uid = String(document.getElementById("user_id")?.value || "").trim();
    const zid = String(document.getElementById("zone_id")?.value || "").trim();
    if (!uid) {
        Swal.fire("Data Belum Lengkap", "Masukkan ID akun tujuan terlebih dahulu.", "warning");
        return;
    }
    if (selectedProduct?.delivery === "pln" && !/^[0-9]{11,12}$/.test(uid)) {
        return Swal.fire("Cek nomor PLN", "Isi nomor meter atau ID pelanggan 11–12 digit.", "warning");
    }
    if (isSelectedPostpaid() && !/^[0-9]{3,30}$/.test(uid)) {
        return Swal.fire("Cek nomor pelanggan", "Masukkan 3–30 digit tanpa spasi.", "warning");
    }
    if ((selectedProviderData?.category === "Data" || ["wallet","voucher"].includes(selectedProduct?.delivery)) && !/^08[0-9]{8,11}$/.test(uid)) {
        Swal.fire("Cek nomor tujuan", "Masukkan nomor HP tujuan 10–13 digit, diawali 08.", "warning");
        return;
    }
    const mode = selectedProduct?.game_target;
    if (mode && (/[\x00-\x1f\x7f]/.test(uid+zid) || getCheckoutQuoteContext().targetId.length>255)) {
        return Swal.fire("Cek tujuan", "Salin ID dan server tanpa karakter kontrol. Maksimal 255 karakter.", "warning");
    }
    if (mode === "numeric" && !/^[0-9]+$/.test(uid)) {
        return Swal.fire("Cek ID pemain", "Masukkan ID berupa angka.", "warning");
    }
    if (mode === "riot" && !/^[^#\r\n]+#[^#\s]+$/.test(uid)) {
        return Swal.fire("Cek Riot ID", "Masukkan nama dan tag, misalnya Pemain#ID1.", "warning");
    }
    if (["player", "openid"].includes(mode) && !/^[a-zA-Z0-9_-]+$/.test(uid)) {
        return Swal.fire("Cek ID akun", "Salin ID akun tanpa spasi atau tanda kurung.", "warning");
    }
    if (mode === "uidserver" && (!/^[A-Za-z0-9_-]+$/.test(uid) || !/^[A-Za-z0-9_-]+(?: [A-Za-z0-9_-]+)*$/.test(zid))) {
        return Swal.fire("Cek UID dan Server", "Isi UID dan server di kolom terpisah tanpa tanda | atau kurung.", "warning");
    }
    const accountId = mode === "serverjoin" ? "UID " + uid + " · ID server " + zid : mode === "uidserver" ? "UID " + uid + " · Server " + zid : zid ? `${uid} (${zid})` : uid;
    const checkoutPhone = String(document.getElementById("wa_pembeli")?.value || "").trim();
    if (!isValidCheckoutPhone(checkoutPhone)) {
        Swal.fire("Nomor WhatsApp Belum Valid", "Masukkan nomor WhatsApp aktif untuk validasi promo dan bantuan pesanan.", "warning");
        return;
    }

    if (mode !== "uidserver" && document.getElementById("zone_id") && (!/^\d+$/.test(uid) || !/^\d+$/.test(zid))) {
        Swal.fire("Cek ID tujuan", mode === "serverjoin" ? "Isi UID dan ID server dengan angka." : "Isi User ID dan Zone ID dengan angka.", "warning");
        return;
    }
    let nickname = document.getElementById("player-nickname").dataset.name || "Belum terverifikasi";
    // 4. Gunakan quote server yang masih sesuai dengan seluruh konteks checkout.
    let adminFee = 0;
    let resolvedBasePrice = Number(selectedPrice || 0);
    let originalPrice = Math.max(resolvedBasePrice, numberOrFallback(window.selectedOriginalPrice, selectedPrice || 0));
    let discountAmount = Math.max(0, originalPrice - resolvedBasePrice);
    let totalPrice = resolvedBasePrice;
    let promoLabel = "-";
    let authoritativeQuote = null;
    const method = normalizePaymentCode(document.getElementById("method")?.value);
    if (!method) {
        Swal.fire("Metode Pembayaran Belum Tersedia", "Metode pembayaran belum berhasil dimuat. Silakan muat ulang halaman atau coba lagi beberapa saat lagi.", "warning");
        if (continueButton) continueButton.disabled = false;
        return;
    }
    if (continueButton) continueButton.disabled = true;

    if (isSelectedPostpaid()) {
        try {
            Swal.fire({
                title: "Cek Tagihan...",
                html: '<div class="spinner-border text-warning my-3"></div>',
                showConfirmButton: false,
                allowOutsideClick: false,
                allowEscapeKey: false
            });
            const postpaid = await preparePostpaidOrder(uid, method);
            lastConfirmedQuoteKey = postpaid.key;
            nickname = postpaid.customer_name || "Pelanggan Pascabayar";
            resolvedBasePrice = Number(postpaid.base_amount || 0);
            originalPrice = Math.max(resolvedBasePrice, firstFiniteNumber([
                postpaid.subtotal,
                postpaid.original_amount,
                postpaid.original_price,
            ], resolvedBasePrice));
            discountAmount = Math.max(0, firstFiniteNumber([postpaid.discount_amount], originalPrice - resolvedBasePrice));
            adminFee = Number(postpaid.payment_fee || 0);
            totalPrice = Number(postpaid.total || 0);
            promoLabel = promoLabelForQuote(normalizeCheckoutQuote(postpaid, getCheckoutQuoteContext(), "postpaid"));
            Swal.close();
        } catch (error) {
            Swal.fire("Cek Tagihan Gagal", error.message, "error");
            if (continueButton) continueButton.disabled = false;
            return;
        }
    } else {
        try {
            const quote = await ensureFreshPaymentQuote();
            authoritativeQuote = quote;
            resolvedBasePrice = Number(quote.base_amount || 0);
            originalPrice = Math.max(resolvedBasePrice, Number(quote.original_amount || resolvedBasePrice));
            discountAmount = Math.max(0, Number(quote.discount_amount || (originalPrice - resolvedBasePrice)));
            adminFee = Number(quote.payment_fee || 0);
            totalPrice = Number(quote.total || 0);
            promoLabel = promoLabelForQuote(quote);
            lastConfirmedQuoteKey = quote.key;
        } catch (error) {
            Swal.fire("Harga Belum Siap", error.message || "Gagal menghitung total terbaru. Silakan coba lagi.", "error");
            if (continueButton) continueButton.disabled = false;
            return;
        }
    }

    const freeCheckout = isSelectedPostpaid() ? pendingPostpaidOrder.free_checkout : shouldUseFreeCheckout(authoritativeQuote);
    if (method === "WALLET" && !freeCheckout && (!customerToken || !currentCustomer)) {
        Swal.fire("Login Diperlukan", "Login akun customer dulu untuk membayar dengan Wallet.", "warning");
        if (continueButton) continueButton.disabled = false;
        return;
    }

    if (!isSelectedPostpaid()) nickname = document.getElementById("player-nickname").dataset.name || "Belum terverifikasi";
    const unverified = selectedProviderData?.category === "Games" && !selectedProduct?.delivery &&
        !isSelectedPostpaid() && nickname === "Belum terverifikasi";
    const ack = document.getElementById("conf-target-check");
    document.getElementById("conf-target-review").hidden = !unverified;
    ack.checked = false;
    ack.required = unverified;
    ack.onchange = () => { document.getElementById("btnEksekusi").disabled = ack.required && !ack.checked; };
    ack.onchange();
    document.getElementById("conf-nick").classList.toggle("text-warning", unverified);
    document.getElementById("conf-nick").classList.toggle("text-success", !unverified);
    // 5. Isi Data ke Modal Konfirmasi
    document.getElementById("conf-game").innerText = selectedProvider;
    document.getElementById("conf-id").innerText = accountId;
    document.getElementById("conf-nick").innerText = nickname; // Nickname ditaruh di sini
    document.getElementById("conf-item").innerText = selectedItemName;
    document.getElementById("conf-method").innerText = trialStore ? getPaymentChannelByCode(method)?.name || method : paymentMethodDisplay(freeCheckout ? "FREE_PROMO" : method);
    
    document.getElementById("conf-base-price").innerText = formatCurrency(originalPrice);
    const discountNode = document.getElementById("conf-discount");
    if (discountNode) discountNode.innerText = discountAmount > 0 ? `- ${formatCurrency(discountAmount)}` : formatCurrency(0);
    const promoNode = document.getElementById("conf-promo");
    if (promoNode) promoNode.innerText = promoLabel;
    document.getElementById("conf-fee").innerText = formatCurrency(adminFee);
    document.getElementById("conf-price").innerText = formatCurrency(totalPrice);

    // 6. Tampilkan Modalnya ke layar
    document.getElementById("btnEksekusi").textContent = trialStore ? "Buat pesanan uji" : freeCheckout ? "Konfirmasi pesanan gratis" : "Bayar sekarang";
    lastConfirmedAmount = totalPrice;
    confirmModal.show();
    if (continueButton) continueButton.disabled = false;
}

async function eksekusiBeli() {
    const ack = document.getElementById("conf-target-check");
    if (ack.required && !ack.checked) return ack.focus();
    const btn = document.getElementById("btnEksekusi");
    btn.disabled = true;
    btn.innerText = "Memproses...";

    if (!checkoutEnabled || !lastConfirmedQuoteKey || lastConfirmedQuoteKey !== getCheckoutQuoteContext().key
        || !Number.isSafeInteger(lastConfirmedAmount) || (isSelectedPostpaid() && pendingPostpaidOrder?.key !== lastConfirmedQuoteKey)) {
        btn.disabled = false;
        btn.innerText = "Bayar sekarang";
        confirmModal.hide();
        Swal.fire("Data Berubah", "Data checkout berubah setelah dikonfirmasi. Periksa total terbaru lalu lanjutkan kembali.", "warning");
        updateCheckoutSummary();
        return;
    }

    const uid = String(document.getElementById("user_id")?.value || "").trim();
    const zid = String(document.getElementById("zone_id")?.value || "").trim();
    const wa_pembeli = String(document.getElementById("wa_pembeli")?.value || "").trim();
    if (!isValidCheckoutPhone(wa_pembeli)) {
        btn.disabled = false;
        btn.innerText = "Bayar sekarang";
        confirmModal.hide();
        Swal.fire("Nomor WhatsApp Belum Valid", "Masukkan nomor WhatsApp aktif sebelum membuat pesanan.", "warning");
        return;
    }
    
    const target_id = getCheckoutQuoteContext().targetId;
    const method = normalizePaymentCode(document.getElementById("method")?.value);
    const nickname = ack.required ? "-" : document.getElementById("player-nickname").dataset.name || "-";
    if (!checkoutIdempotencyKey || attemptContext !== lastConfirmedQuoteKey) {
        attemptContext = lastConfirmedQuoteKey;
        checkoutIdempotencyKey = window.crypto?.randomUUID?.() || `checkout-${Date.now()}-${Math.random().toString(16).slice(2)}`;
    }

    try {
        const requestHeaders = { "Content-Type": "application/json" };
        if (customerToken) requestHeaders["customer-token"] = customerToken;
        requestHeaders["Idempotency-Key"] = checkoutIdempotencyKey;
        const postpaid = isSelectedPostpaid();
        const payload = {
            phone: wa_pembeli, method, promo_code: appliedPromoCode, confirmed_total: lastConfirmedAmount,
            ...(zid ? {user_id: uid, zone_id: zid} : {}),
            ...(postpaid ? { preview_only: false, customer_no: uid, sku: selectedSku }
                : { target_id, provider: selectedProvider, nominal: selectedSku, nickname })
        };
        const res = await shopRequest(postpaid ? "/api/postpaid/inquiry" : "/topup", {
            method: "POST", headers: requestHeaders, body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (!res.ok) throw new Error(quoteErrorMessage(data, "Checkout gagal diproses."));

        checkoutIdempotencyKey = "";
        lastConfirmedQuoteKey = "";
        lastConfirmedAmount = null;
        pendingPostpaidOrder = null;
        rememberOrderAccess(data);
        currentPopupStatus = null; // Reset status popup
        currentPopupPaymentKey = null;
        
        confirmModal.hide();
        
        if (data.wallet_paid) {
            await loadCustomerSession();
            Swal.fire({
                title: 'Wallet Berhasil',
                html: '<div class="spinner-border text-success my-3"></div><br><p>Saldo wallet terpotong. Pesanan sedang diproses.</p>',
                showConfirmButton: false,
                allowOutsideClick: false,
                allowEscapeKey: false
            });
            updateStatusRealtime();
            return;
        }

        if (data.free_checkout) {
            showStatusResult("processing", data);
            updateStatusRealtime();
            return;
        }

        showStatusResult("pending_payment", data);
        updateStatusRealtime(); 
        
    } catch (err) {
        Swal.fire("Gagal", err.message, "error");
    } finally {
        btn.disabled = false;
        btn.innerText = "Bayar sekarang";
    }
}

let statusTimer;
let statusSequence = 0;
function scheduleStatusCheck(delay = 5000) {
    clearTimeout(statusTimer);
    statusTimer = setTimeout(updateStatusRealtime, delay);
}

async function updateStatusRealtime() {
    if (!currentOrderId) return;
    clearTimeout(statusTimer);
    const orderId = currentOrderId;
    const sequence = ++statusSequence;
    try {
        const res = await shopRequest("/topup/" + encodeURIComponent(orderId), { headers: orderAccessHeaders() });
        if (sequence !== statusSequence || currentOrderId !== orderId) return;
        if (!res.ok) {
            if ([401, 403, 404].includes(res.status)) {
                clearRememberedOrder(orderId);
                Swal.fire("Pesanan belum bisa dibuka", `Gunakan akun atau perangkat saat memesan. Simpan ID ${orderId} untuk bantuan.`, "warning");
                return;
            }
            throw new Error("Status sementara tidak tersedia");
        }

        const data = await res.json();
        if (sequence !== statusSequence || currentOrderId !== orderId) return;
        const stage = (data.stage || "pending_payment").toLowerCase();
        
        if (stage === "payment_review" || stage === "refunded") {
            const refund = stage === "refunded";
            if (currentPopupStatus !== stage) {
                currentPopupStatus = stage;
                Swal.fire({
                    title: refund ? "Dana dikembalikan" : "Pembayaran sedang diperiksa",
                    text: refund ? "Pengembalian tercatat untuk pesanan "+orderId+"." :
                        "Jangan bayar lagi. Lacak pesanan "+orderId+" atau hubungi LIXAFA Care.",
                    icon: "info", confirmButtonText:"Tutup"
                });
            }
            clearRememberedOrder(orderId, true);
        } else if (stage === "success") {
            if (currentPopupStatus !== "success") {
                Swal.fire({
                    title: trialStore ? 'Simulasi berhasil' : 'Berhasil!',
                    text: trialStore ? `ID uji ${orderId}. Produk tidak dikirim dan saldo tidak berubah.` : `Pesanan ${orderId} berhasil dikirim. Simpan ID ini untuk mengecek kembali statusnya.`,
                    icon: 'success',
                    background: '#111111',
                    color: '#f5f5f5',
                    confirmButtonColor: '#C19B32',
                    confirmButtonText: 'Tutup'
                }).then(() => { location.reload(); }); // Langsung refresh kalau di-close
                currentPopupStatus = "success";
            }
            clearRememberedOrder(orderId, true);
        } else if (stage === "failed") {
            if (currentPopupStatus !== "failed") {
                Swal.fire({
                    title: 'Pesanan belum berhasil',
                    text: trialStore ? (data.payment_status==="EXPIRED"?"Tagihan uji kedaluwarsa.":"Pembayaran uji gagal. Tidak ada uang yang dipotong.") : String(data.payment_status).toUpperCase() === "PAID"
                        ? `Pembayaran sudah masuk. Jangan bayar lagi. Hubungi bantuan dengan ID ${orderId} untuk pemeriksaan.`
                        : `Cek status pembayaran untuk pesanan ${orderId}. Bila saldo terpotong, hubungi bantuan sebelum membeli lagi.`,
                    icon: 'error',
                    background: '#111111',
                    color: '#f5f5f5',
                    confirmButtonColor: '#C19B32',
                    confirmButtonText: 'Tutup'
                }).then(() => { location.reload(); });
                currentPopupStatus = "failed";
            }
            clearRememberedOrder(orderId, true);
        } else if (stage === "processing") {
            showStatusResult("processing", data);
            scheduleStatusCheck();
        } else if (stage === "provider_pending") {
            showStatusResult("provider_pending", data);
            scheduleStatusCheck();
        } else if (stage === "pending_payment") {
            showStatusResult("pending_payment", data);
            scheduleStatusCheck();
        } else {
            showStatusResult("processing", data);
            scheduleStatusCheck();
        }
    } catch {
        if (sequence !== statusSequence || currentOrderId !== orderId) return;
        if (currentPopupStatus !== "offline") {
            currentPopupStatus = "offline";
            Swal.fire("Menunggu koneksi", `ID pesanan ${orderId} tersimpan. Status akan dicek lagi. Jangan bayar ulang.`, "info");
        }
        scheduleStatusCheck(10000);
    }
}

function showStatusResult(status, orderData = {}) {
    const paymentKey = [
        orderData.id || currentOrderId || "",
        orderData.payment_name || "",
        orderData.payment_creation_pending || false,
        orderData.invoice_url || "",
        orderData.pay_code || "",
        orderData.qr_url || "",
        orderData.qr_string || "",
        orderData.payment_expired_at || orderData.expired_time || "",
    ].join("|");
    if (currentPopupStatus === status && currentPopupPaymentKey === paymentKey) return;
    currentPopupStatus = status;
    currentPopupPaymentKey = paymentKey;

    if (status === "pending_payment" && orderData.payment_creation_pending) {
        Swal.fire({
            title: "Tagihan sedang diperiksa",
            text: `Simpan ID ${orderData.id || currentOrderId}. Jangan buat pesanan atau pembayaran baru. Status akan diperbarui otomatis.`,
            icon: "info", confirmButtonText: "Tutup"
        });
    } else if (status === "pending_payment") {
        Swal.fire({
            title: trialStore ? 'Pembayaran uji' : 'Selesaikan Pembayaran',
            html: `
                ${renderPaymentGuide(orderData)}
                ${trialStore ? `<div class="text-break small">ID uji · <code>${escapeHtml(orderData.id)}</code></div>` : ""}
                ${trialActions(orderData)}
                <button onclick="updateStatusRealtime()" class="btn btn-warning rounded-pill px-4 py-2 mt-3 fw-bold w-100">
                    <i class="bi bi-arrow-repeat"><svg aria-hidden="true" width="1em" height="1em" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 11a9 9 0 0 1 17-3M20 3v5h-5M21 13a9 9 0 0 1-17 3M4 21v-5h5"/></svg></i> Cek Status
                </button>
                <button onclick="batalkanTransaksi()" class="btn btn-outline-danger rounded-pill px-4 py-2 mt-3 fw-bold w-100">
                    <i class="bi bi-x-circle"><svg aria-hidden="true" width="1em" height="1em" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM8 8l8 8m0-8-8 8"/></svg></i> Batalkan pesanan
                </button>
                <p class="small text-muted mt-3">Popup ini akan otomatis berubah jika pembayaran sudah terdeteksi.</p>
            `,
            showConfirmButton: false,
            allowOutsideClick: false,
            allowEscapeKey: false,
            background: '#111111',
            color: '#f5f5f5'
        });
    } else if (status === "processing") {
        Swal.fire({
            title: trialStore ? 'Simulasi pengiriman' : 'Menunggu Pesanan Dikirim',
            html: `
                <div class="spinner-border text-success my-3" role="status" style="width: 3rem; height: 3rem;"></div><br>
                <h5 class="text-success fw-bold mb-2">${trialStore?"Pembayaran uji diterima.":"Pembayaran diterima, pesanan sedang dikirim ke provider."}</h5>
                <p class="small text-muted">${trialStore?"Menunggu hasil simulasi. Pemasok tidak dihubungi.":"Mohon tunggu sebentar, pesanan sedang dikirim ke provider dan akan otomatis berubah jika sudah masuk."}</p>
            `,
            showConfirmButton: false,
            allowOutsideClick: false,
            allowEscapeKey: false,
            background: '#111111',
            color: '#f5f5f5'
        });
    } else if (status === "provider_pending") {
        Swal.fire({
            title: 'Menunggu Provider',
            html: `
                <div class="spinner-border text-warning my-3" role="status" style="width: 3rem; height: 3rem;"></div><br>
                <h5 class="text-warning fw-bold mb-2">Pesanan sudah dikirim ke provider</h5>
                <p class="small text-muted">Sekarang sistem menunggu konfirmasi dari provider. Silakan tunggu, status akan berubah otomatis saat sukses.</p>
            `,
            showConfirmButton: false,
            allowOutsideClick: false,
            allowEscapeKey: false,
            background: '#111111',
            color: '#f5f5f5'
        });
    }
}

// FITUR BARU: BATALKAN TRANSAKSI
// FITUR BARU: BATALKAN TRANSAKSI (SAMPAI KE DATABASE)
window.batalkanTransaksi = function() {
    Swal.fire({
        title: 'Batalkan Pesanan?',
        text: "Tagihan di penyedia bisa tetap aktif. Jangan bayar QR atau kode lama setelah batal. Kalau sudah membayar, kembali dan cek status.",
        icon: 'warning',
        showCancelButton: true,
        confirmButtonColor: '#d33',
        cancelButtonColor: '#6c757d',
        confirmButtonText: 'Ya, Batalkan!',
        cancelButtonText: 'Kembali'
    }).then(async (result) => { // PERBAIKAN: Tambah async di sini
        if (result.isConfirmed) {
            
            // 1. LAPOR KE SERVER BUAT GANTI STATUS DATABASE JADI CANCELED
            if (currentOrderId) {
                try {
                    const cancelResponse = await shopRequest(`/topup/${currentOrderId}/cancel`, {
                        method: "POST",
                        headers: orderAccessHeaders(),
                    });
                    if (!cancelResponse.ok) {
                        const payload = await cancelResponse.json().catch(() => ({}));
                        throw new Error(payload.detail || "Transaksi tidak bisa dibatalkan.");
                    }
                } catch(e) {
                    console.error("Gagal lapor ke server", e);
                    Swal.fire("Tidak Bisa Dibatalkan", e.message || "Transaksi sudah tidak bisa dibatalkan.", "warning");
                    currentPopupStatus = null;
                    currentPopupPaymentKey = null;
                    updateStatusRealtime();
                    return;
                }
            }

            const canceledId = currentOrderId;
            // 2. Hapus ingatan tagihan dari browser
            clearRememberedOrder();
            currentPopupPaymentKey = null;
            
            Swal.fire({
                title: 'Dibatalkan!',
                text: 'Pesanan dibatalkan di LIXAFA. Jangan bayar tagihan lama meski masih aktif. Jika sudah terbayar, hubungi admin dengan ID pesanan ' + canceledId,
                icon: 'info',
                confirmButtonText: 'Mengerti'
            }).then(() => {
                location.reload(); // Refresh halaman biar bersih total
            });
        } else {
            // Kalau gajadi batal, pancing popup tagihannya biar muncul lagi
            currentPopupStatus = null; 
            currentPopupPaymentKey = null;
            updateStatusRealtime();
        }
    });
}

// FITUR CEK PESANAN
let trackingRequest = null;

function clearTrackingResult() {
    trackingRequest?.abort();
    trackingRequest = null;
    const result = document.getElementById("hasil_cek_pesanan");
    result.classList.add("d-none");
    result.replaceChildren();
    document.querySelector("#trackingForm button").removeAttribute("aria-disabled");
}

async function cekStatusPesanan() {
    const input = document.getElementById("input_cek_pesanan");
    const identifier = input.value.trim();
    const resultBox = document.getElementById("hasil_cek_pesanan");
    clearTrackingResult();
    resultBox.classList.remove("d-none");
    if (!identifier || /[\s/?#]/.test(identifier) || /^\.{1,2}$/.test(identifier)) {
        resultBox.textContent = "Cek lagi ID pesananmu. Salin ID saja, tanpa spasi atau alamat web.";
        input.focus();
        return;
    }

    const request = new AbortController();
    trackingRequest = request;
    const submit = document.querySelector("#trackingForm button");
    submit.setAttribute("aria-disabled", "true");
    resultBox.textContent = "Mencari pesanan…";
    try {
        const response = await shopRequest(`/topup/${encodeURIComponent(identifier)}`, {
            headers: orderAccessHeaders(identifier),
            signal: request.signal,
        });
        const data = await response.json();
        if (trackingRequest !== request) return;

        if (!response.ok) {
            resultBox.innerHTML = `<div class="text-danger fw-bold"><i class="bi bi-x-circle"><svg aria-hidden="true" width="1em" height="1em" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM8 8l8 8m0-8-8 8"/></svg></i> ${escapeHtml(typeof data.detail === "string" ? data.detail : "Pesanan tidak ditemukan. Cek lagi ID pesananmu.")}</div>`;
            return;
        }

        // Tentukan warna badge status
        let badgeColor = "bg-secondary";
        let statusText = data.status;
        
        if (data.stage === "refunded") statusText = "Dana dikembalikan";
        else if (data.payment_review) statusText = "Pembayaran sedang diperiksa";
        else if (["CANCELED", "CANCELLED"].includes(data.payment_status)) statusText = "Dibatalkan";
        else if (statusText === "SUCCESS") { badgeColor = "bg-success"; statusText = "Berhasil"; }
        else if (statusText === "UNPAID") { badgeColor = "bg-danger"; statusText = "Belum dibayar"; }
        else if (statusText === "PAID" || statusText === "PROCESSING") {
            badgeColor = "bg-warning text-dark";
            statusText = "Diproses";
        } else if (statusText === "FAILED") { badgeColor = "bg-danger"; statusText = "Gagal"; }
        else if (statusText === "EXPIRED") statusText = "Kedaluwarsa";

        const timeline = Array.isArray(data.timeline) ? data.timeline : [];
        const timelineHtml = timeline.length ? `
            <div class="mt-3">
                ${timeline.map((step) => `
                    <div class="d-flex gap-2 align-items-start mb-2">
                        <span class="badge ${step.done ? "bg-success" : (step.active ? "bg-warning text-dark" : "bg-secondary")}">${step.done ? "OK" : (step.active ? "..." : "-")}</span>
                        <div>
                            <div class="fw-semibold">${escapeHtml(step.label || "-")}</div>
                            <div class="small text-muted">${escapeHtml(step.description || "")}</div>
                        </div>
                    </div>
                `).join("")}
            </div>` : "";

        // Susun tampilan hasil
        let htmlResult = `
            <div class="d-flex justify-content-between align-items-center border-bottom border-dark pb-2 mb-2">
                <span class="small text-muted">Status:</span>
                <span class="badge ${badgeColor}">${escapeHtml(statusText || "-")}</span>
            </div>
            <div class="small">
                <div class="d-flex justify-content-between mb-1"><span class="text-muted">ID pesanan</span><code>${escapeHtml(data.id || "-")}</code></div>
                <div class="d-flex justify-content-between mb-1"><span class="text-muted">Produk</span><strong>${escapeHtml(data.product_name || data.nominal_name || "-")}</strong></div>
                <div class="d-flex justify-content-between mb-1"><span class="text-muted">Target</span><span>${escapeHtml(data.target_id || "-")}</span></div>
                <div class="d-flex justify-content-between mb-1"><span class="text-muted">Metode</span><span>${escapeHtml(data.payment_name || data.payment_method || "-")}</span></div>
                <div class="d-flex justify-content-between mb-1"><span class="text-muted">Total</span><strong>${formatCurrency(data.amount || 0)}</strong></div>
                ${data.sn ? `<div class="d-flex justify-content-between mb-1"><span class="text-muted">${data.delivery==="pln"?"Token PLN":data.delivery==="voucher"?"Kode voucher":"Nomor seri"}</span><strong class="text-break ms-2" style="user-select:all">${escapeHtml(data.sn)}</strong></div>` :
                    data.stage==="success" && ["pln","voucher"].includes(data.delivery) ? '<p class="text-warning">Kode belum diterima. Hubungi LIXAFA Care dengan ID pesanan ini. Jangan beli ulang.</p>' : ""}
                ${data.note ? `<div class="mt-2 text-muted">${escapeHtml(data.note)}</div>` : ""}
            </div>
            ${timelineHtml}
        `;

        if (data.payment_review) {
            htmlResult += '<p class="text-warning">Jangan bayar lagi. Hubungi LIXAFA Care dengan ID pesanan ini.</p>';
        } else if (["CANCELED", "CANCELLED"].includes(data.payment_status)) {
            htmlResult += '<p class="text-warning">Pesanan dibatalkan. Jangan bayar tagihan lama. Jika sudah membayar, hubungi admin dengan ID pesanan.</p>';
        } else if (data.can_pay || data.payment_status === "UNPAID") {
            htmlResult += `
                <div class="mt-3">
                    <p class="small mb-2">Pesanan belum dibayar, selesaikan pembayaran dari detail berikut:</p>
                    ${renderPaymentGuide(data)}
                </div>
            `;
        }

        resultBox.innerHTML = htmlResult + `<button class="btn btn-outline-warning mt-3" data-care-open="${escapeHtml(data.id || identifier)}">Butuh bantuan?</button>`;

    } catch (error) {
        if (trackingRequest === request) resultBox.textContent = "Status belum bisa dimuat. Coba lagi sebentar.";
    } finally {
        if (trackingRequest === request) {
            trackingRequest = null;
            submit.removeAttribute("aria-disabled");
        }
    }
}

window.__lixafaCheckoutFrontend = Object.freeze({
    normalizeCheckoutSku,
    normalizePaymentCode,
    normalizeVoucherCode,
    isValidCheckoutPhone,
    buildCheckoutQuotePayload,
    buildCheckoutQuoteHeaders,
    structuredQuoteError,
    deriveCheckoutControlState,
    selectionPromoTransition,
    paymentMethodPromoTransition,
    isQuoteResponseCurrent,
    isPaymentChannelResponseCurrent,
    derivePaymentChannelLoadState,
    shouldUseFreeCheckout,
    hasAuthoritativeQuoteTotals,
    normalizeCheckoutQuote,
});
