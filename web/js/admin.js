async function loadLoginBranding() {
    try {
        const res = await fetch("/api/site-settings");
        if (!res.ok) return;
        const data = await res.json();
        const title = document.getElementById("loginTitle");
        const logo = document.getElementById("loginLogo");
        const siteName = data.site_name || "LIXAFA";
        if (title) title.innerText = `${siteName} Dashboard`;
        if (logo) {
            logo.innerHTML = "";
            logo.classList.add("has-image");
            const img = document.createElement("img");
            img.src = data.logo_url || "/web/lixafa.webp";
            img.alt = siteName;
            logo.appendChild(img);
        }
    } catch (error) {
        console.error("Gagal memuat branding login:", error);
    }
}

const field = id => document.getElementById(id);
localStorage.removeItem("admin_token");
localStorage.removeItem("admin_user");
field("back").onclick = () => location.replace("/admin");

async function login() {
    const submit = field("enter");
    const message = field("msg");
    if (submit.disabled) return;
    submit.disabled = true;
    message.textContent = "";
    try {
        const res = await fetch("/admin/login", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                username: field("username").value.trim(), password: field("password").value,
                otp: field("otp").value || null
            })
        });
        const data = await res.json();
        if (!res.ok) {
            message.textContent = res.status === 429 ? "Terlalu banyak percobaan. Tunggu satu menit."
                : typeof data.detail === "string" ? data.detail : "Periksa isian dan coba lagi.";
            field("otp").select();
            return;
        }
        if (data.step) {
            const enrolling = data.step === "enroll";
            field("credentials").hidden = true;
            field("verification").hidden = field("back").hidden = false;
            field("enroll").hidden = !enrolling;
            field("hint").textContent = enrolling
                ? "Pindai kode ini dengan Google Authenticator atau aplikasi sejenis."
                : "Buka aplikasi autentikator untuk menyelesaikan login.";
            if (enrolling) {
                field("qr").src = data.qr;
                field("manual").textContent = data.key;
            }
            field("otp").required = true;
            field("otp").value = "";
            field("otp").focus();
            submit.textContent = "Verifikasi dan masuk";
            return;
        }
        field("password").value = "";
        window.location.replace("/admin-dashboard");
    } catch {
        message.textContent = "Koneksi terputus. Silakan coba lagi.";
    } finally {
        submit.disabled = false;
    }
}

window.addEventListener("pageshow", event => { if (event.persisted) location.reload(); });
document.addEventListener("DOMContentLoaded", loadLoginBranding);
