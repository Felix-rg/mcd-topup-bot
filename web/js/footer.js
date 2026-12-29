// Standalone content pages don't load the checkout bundle.
(async () => {
    const box = document.getElementById("footerPaymentChannels");
    if (!box) return;
    try {
        const site = await fetch("/api/site-settings").then(r => r.json());
        if (!site.checkout_enabled) {
            box.textContent = "Pembayaran sedang ditutup";
            return;
        }
        const {channels} = await fetch("/api/payment/channels").then(r => r.json());
        const seen = new Set();
        box.replaceChildren();
        for (const channel of channels || []) {
            if (!channel.active || channel.maintenance || channel.code === "WALLET") continue;
            const label = channel.name || channel.code;
            const src = channel.icon_url;
            if (seen.has(src || label)) continue;
            seen.add(src || label);
            const chip = document.createElement("span");
            chip.className = "fp-logo";
            chip.textContent = label;
            if (/^(https:\/\/|\/(?!\/))/.test(src || "")) {
                const img = new Image();
                img.alt = label;
                img.referrerPolicy = "no-referrer";
                img.dataset.providerLogo = "";
                img.onerror = () => { chip.textContent = label; };
                img.src = src;
                chip.replaceChildren(img);
            }
            box.append(chip);
            if (seen.size >= 12) break;
        }
        if (!box.childElementCount) box.textContent = "Belum tersedia";
    } catch {
        box.textContent = "Metode pembayaran belum bisa dimuat";
    }
})();
