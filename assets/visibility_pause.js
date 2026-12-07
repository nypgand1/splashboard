/* Pause background dcc.Interval polling when the browser tab is hidden. */
(function () {
    var INTERVAL_IDS = ['home-interval', 'ts-interval', 'interval-component'];

    function syncVisibility() {
        if (!window.dash_clientside || typeof window.dash_clientside.set_props !== 'function') {
            return;
        }
        var hidden = Boolean(document.hidden);
        for (var i = 0; i < INTERVAL_IDS.length; i += 1) {
            var id = INTERVAL_IDS[i];
            try {
                window.dash_clientside.set_props(id, {disabled: hidden});
            } catch (_err) {
                // Interval is not mounted on the current page.
            }
        }
    }

    document.addEventListener('visibilitychange', syncVisibility);
})();
