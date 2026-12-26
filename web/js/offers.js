const search = document.getElementById("findOffer");
search?.addEventListener("input", () => {
    const query = search.value.trim().toLowerCase();
    let count = 0;
    for (const card of document.querySelectorAll(".promo-card")) {
        card.hidden = !card.textContent.toLowerCase().includes(query);
        if (!card.hidden) count++;
    }
    document.getElementById("offerCount").textContent = count + " Promo Aktif";
    document.getElementById("noOffer").hidden = count !== 0;
});
for (const box of document.querySelectorAll(".promo-code-box,.promo-code-card")) {
    const code = box.querySelector("strong");
    const button = document.createElement("button");
    button.className = "copy-code";
    button.textContent = "Salin kode";
    button.setAttribute("aria-live", "polite");
    box.append(button);
    button.onclick = async () => {
        try {
            await navigator.clipboard.writeText(code.textContent);
            button.textContent = "Tersalin ✓";
        } catch {
            const range = document.createRange();
            range.selectNodeContents(code);
            const selection = window.getSelection();
            selection.removeAllRanges();
            selection.addRange(range);
            button.textContent = "Salin manual";
        }
        setTimeout(() => { button.textContent = "Salin kode"; }, 2500);
    };
}
// A direct link can also be the fallback destination when no campaigns are active.
if (document.referrer && document.body.classList.contains("detail")) {
    const previous = new URL(document.referrer);
    if (previous.origin === location.origin && previous.pathname === "/promo/latest") {
        const back = document.querySelector(".page-back");
        back.href = "/promo/latest";
        back.textContent = "← Semua promo";
    }
}
