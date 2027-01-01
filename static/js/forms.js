/* Small things that save people a second try at a form. */
(function () {
    // ----- "myband.com" is a fine answer to "Website" -----
    // Browsers refuse an address without https://, and don't say why.
    const HAS_SCHEME = /^[a-z][a-z0-9+.-]*:(?!\d)/i;  // but "site.com:8080" has a port

    function completeAddress(input) {
        const text = input.value.trim();
        if (text && !HAS_SCHEME.test(text)) input.value = "https://" + text.replace(/^\/+/, "");
    }

    function completeAddresses(form) {
        if (form) form.querySelectorAll("input[type=url]").forEach(completeAddress);
    }

    // Capturing, so these run before a button's own action or the browser's check.
    document.addEventListener("change", (event) => {
        if (event.target.matches("input[type=url]")) completeAddress(event.target);
    }, true);
    document.addEventListener("click", (event) => {
        const button = event.target.closest("button, input[type=submit]");
        if (button) completeAddresses(button.form);
    }, true);
    document.addEventListener("keydown", (event) => {
        if (event.key === "Enter" && event.target.matches("input")) completeAddresses(event.target.form);
    }, true);

    // ----- A second tap while a form is being sent would save it twice -----
    const WAIT_MS = 30000;  // then allow another try, in case the connection died
    let sent = [];

    function release(form) {
        delete form.dataset.sent;
        form.removeAttribute("aria-busy");
    }

    document.addEventListener("submit", (event) => {
        const form = event.target;
        // HTMX and "Are you sure?" questions have already stopped these.
        if (event.defaultPrevented || form.method !== "post") return;
        if (form.dataset.sent) return event.preventDefault();
        form.dataset.sent = "true";
        form.setAttribute("aria-busy", "true");
        sent.push(form);
        setTimeout(() => release(form), WAIT_MS);
    });

    // The Back button can bring the page back exactly as it was left.
    window.addEventListener("pageshow", () => {
        sent.forEach(release);
        sent = [];
    });

    // ----- Step-by-step forms reopen at the step with the problem -----
    window.firstStepWithProblem = function (root) {
        const field = root.querySelector("[data-step] [aria-invalid=true]");
        return field ? Number(field.closest("[data-step]").dataset.step) : 1;
    };
})();
