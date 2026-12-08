/* Pause background dcc.Interval polling when the browser tab is hidden.
 * Respects server-controlled data-*-poll-active="0" flags so returning a tab
 * to the foreground never re-enables an interval that the page disabled.
 */
(function () {
    var INTERVAL_ATTRS = {
        'home-interval': 'data-home-poll-active',
        'ts-interval': null,
        'interval-component': 'data-game-poll-active'
    };

    function isPollActive(attrName) {
        if (!attrName || !document.body) {
            return true;
        }
        return document.body.getAttribute(attrName) !== '0';
    }

    function syncVisibility() {
        if (!window.dash_clientside || typeof window.dash_clientside.set_props !== 'function') {
            return;
        }
        var hidden = Boolean(document.hidden);
        var ids = Object.keys(INTERVAL_ATTRS);
        for (var i = 0; i < ids.length; i += 1) {
            var id = ids[i];
            var disabled = hidden || !isPollActive(INTERVAL_ATTRS[id]);
            try {
                window.dash_clientside.set_props(id, {disabled: disabled});
            } catch (_err) {
                // Interval is not mounted on the current page.
            }
        }
    }

    document.addEventListener('visibilitychange', syncVisibility);
})();
