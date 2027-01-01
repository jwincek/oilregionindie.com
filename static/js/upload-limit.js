/*
 * Says so when an upload is too big. The web server refuses anything over
 * client_max_body_size (docker/nginx*.conf) before Django sees it, and HTMX
 * ignores the refusal, so without this nothing would happen.
 */
(function () {
    const LIMIT_MB = 20;
    const MB = 1024 * 1024;

    function say(input, text) {
        const anchor = input.closest("label") || input;
        let note = anchor.nextElementSibling;
        if (!note || !note.hasAttribute("data-upload-note")) {
            if (!text) return;
            note = document.createElement("p");
            note.setAttribute("data-upload-note", "");
            note.setAttribute("role", "alert");
            note.className = "text-sm text-red-700 mt-1";
            anchor.after(note);
        }
        note.textContent = text;
    }

    function chosenBytes(form) {
        let total = 0;
        form.querySelectorAll("input[type=file]").forEach((input) => {
            for (const file of input.files) total += file.size;
        });
        return total;
    }

    // Capturing, so this runs before a form that submits itself on change.
    document.addEventListener("change", (event) => {
        const input = event.target;
        if (!input.matches("input[type=file]") || !input.form) return;
        const size = chosenBytes(input.form);
        // Leave a little room for the form's other fields.
        if (size <= (LIMIT_MB - 0.5) * MB) return say(input, "");
        event.stopImmediatePropagation();
        input.value = "";
        say(input, `That's ${Math.ceil(size / MB)} MB. You can upload up to ${LIMIT_MB} MB at a time, ` +
            "so choose a smaller file or fewer at once.");
    }, true);

    // The server refused it anyway, or the connection dropped.
    function failed(event) {
        const form = event.target.closest && event.target.closest("form");
        const input = form && form.querySelector("input[type=file]");
        if (!input) return;
        say(input, event.detail.xhr && event.detail.xhr.status === 413
            ? "That's too big to upload. Choose a smaller file or fewer at once."
            : "The upload didn't go through. Please try again.");
    }
    document.addEventListener("htmx:responseError", failed);
    document.addEventListener("htmx:sendError", failed);
})();
