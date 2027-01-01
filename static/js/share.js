/**
 * The Share button. Phones get their own share menu; other devices get a
 * small window with plain links, so no scripts come from other sites.
 */
document.addEventListener('alpine:init', function() {
    Alpine.data('shareButton', function() {
        return {
            copied: false,

            share: function() {
                var self = this;
                var data = this.$root.dataset;
                // Computers have share menus too, but without Facebook or "copy".
                var onPhone = window.matchMedia('(pointer: coarse)').matches;
                if (!onPhone || !navigator.share) return this.openWindow();
                navigator.share({ title: data.title, text: data.text, url: data.url })
                    .catch(function(error) {
                        // AbortError means they closed the menu.
                        if (error.name !== 'AbortError') self.openWindow();
                    });
            },

            openWindow: function() {
                this.copied = false;
                this.$refs.window.showModal();
            },

            copy: function() {
                var self = this;
                this.$refs.address.select();
                // Only secure pages can copy. Elsewhere the address is left selected.
                if (!navigator.clipboard) return;
                navigator.clipboard.writeText(this.$root.dataset.url).then(
                    function() { self.copied = true; },
                    function() {}
                );
            },
        };
    });

    /* Text to paste elsewhere: templates/community/_copy_text.html */
    Alpine.data('copyText', function() {
        return {
            copied: false,
            copy: function() {
                var self = this;
                this.$refs.text.select();
                if (!navigator.clipboard) return;
                navigator.clipboard.writeText(this.$refs.text.value).then(
                    function() { self.copied = true; },
                    function() {}
                );
            },
        };
    });
});
