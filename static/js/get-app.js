/**
 * The "Get the app" page: shows the steps for the visitor's device.
 * Load it in the page head, because Chrome offers its install prompt once,
 * early, and only to a listener that is already there.
 */
(function() {
    var savedPrompt = null;
    var onPrompt = null;

    window.addEventListener('beforeinstallprompt', function(event) {
        event.preventDefault();
        savedPrompt = event;
        if (onPrompt) onPrompt();
    });

    function detectDevice() {
        var ua = navigator.userAgent;
        // Browsers inside social apps can't install sites.
        if (/FBAN|FBAV|FB_IAB|Instagram|TikTok|musical_ly|Snapchat|Pinterest|\bLine\//.test(ua)) return 'inapp';
        // iPads say they are Macs, but Macs have no touch screen.
        if (/iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)) return 'ios';
        if (/Android/.test(ua)) return 'android';
        return 'computer';
    }

    document.addEventListener('alpine:init', function() {
        Alpine.data('getApp', function() {
            return {
                device: detectDevice(),
                showAll: false,
                canPrompt: savedPrompt !== null,
                installed: window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true,

                init: function() {
                    var self = this;
                    onPrompt = function() { self.canPrompt = true; };
                    window.addEventListener('appinstalled', function() {
                        self.installed = true;
                        self.canPrompt = false;
                    });
                },

                shows: function(device) {
                    return this.showAll || (!this.installed && this.device === device);
                },

                // The browser allows each prompt to be used once.
                install: function() {
                    var prompt = savedPrompt;
                    savedPrompt = null;
                    this.canPrompt = false;
                    if (prompt) prompt.prompt();
                },
            };
        });
    });
})();
