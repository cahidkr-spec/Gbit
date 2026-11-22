/*
  Bunu butun sayfalarda yuklenen bir dosyaya ekle
  (ornegin base.html'in sonuna <script> icinde veya Js.js'in sonuna).

  "yutifade" yazildiginda /api/me'ye sorar. Sadece admin ise /admin'e gider.
  Admin degilse hicbir sey olmaz. Gercek koruma sunucuda (/admin ve
  /api/admin/* route'lari), bu sadece kisayol.
*/
(function () {
    const SECRET = "yutifade";
    let typed = "";
    let lastKeyTime = 0;

    document.addEventListener("keydown", function (event) {
        // Form alanlarina yazarken tetiklenmesin
        const target = event.target;
        const tag = target && target.tagName ? target.tagName.toLowerCase() : "";

        if (
            tag === "input" ||
            tag === "textarea" ||
            tag === "select" ||
            (target && target.isContentEditable)
        ) {
            return;
        }

        if (event.ctrlKey || event.metaKey || event.altKey) return;
        if (!event.key || event.key.length !== 1) return;

        // 2 saniyeden uzun ara verilirse sifirla
        const now = Date.now();
        if (now - lastKeyTime > 2000) typed = "";
        lastKeyTime = now;

        typed = (typed + event.key.toLowerCase()).slice(-SECRET.length);

        if (typed === SECRET) {
            typed = "";

            fetch("/api/me")
                .then(function (response) {
                    return response.ok ? response.json() : null;
                })
                .then(function (data) {
                    if (data && data.is_admin) {
                        window.location.href = "/admin";
                    }
                })
                .catch(function () {});
        }
    });
})();
