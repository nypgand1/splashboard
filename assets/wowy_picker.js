(function () {
    window.dash_clientside = window.dash_clientside || {};
    window.dash_clientside.wowy_picker = window.dash_clientside.wowy_picker || {};

    var _measureSpan = null;
    var _lastScope = null;
    var _resizeRaf = 0;

    function getMeasureSpan() {
        if (_measureSpan && _measureSpan.parentNode) {
            return _measureSpan;
        }
        var span = document.createElement('span');
        span.setAttribute('aria-hidden', 'true');
        span.style.position = 'fixed';
        span.style.top = '-9999px';
        span.style.left = '-9999px';
        span.style.visibility = 'hidden';
        span.style.whiteSpace = 'nowrap';
        span.style.padding = '0';
        span.style.margin = '0';
        span.style.border = '0';
        span.style.pointerEvents = 'none';
        document.body.appendChild(span);
        _measureSpan = span;
        return span;
    }

    function measureText(span, text, fontSize, fontWeight) {
        span.style.fontSize = fontSize;
        span.style.fontWeight = fontWeight;
        span.textContent = String(text || '');
        return span.getBoundingClientRect().width;
    }

    function measureTeamColumnWidth(span, heading, items, fontSize) {
        var titleW = heading ? Math.ceil(measureText(span, heading, fontSize, '700')) : 0;
        var maxItemW = 0;
        // Checkbox box (16px) + Mantine xs label gap (8px) + safety (6px)
        var checkboxAllowance = 30;
        for (var i = 0; i < items.length; i += 1) {
            var lbl = items[i] && items[i].label ? String(items[i].label) : '';
            if (!lbl) {
                continue;
            }
            var w = Math.ceil(measureText(span, lbl, fontSize, '400')) + checkboxAllowance;
            if (w > maxItemW) {
                maxItemW = w;
            }
        }
        return Math.max(titleW, maxItemW);
    }

    function sizeWowyDropdown(store, span, fontSize) {
        var dd = document.querySelector('.oo-wowy-popover-dropdown');
        if (!dd) {
            return;
        }
        var own = Array.isArray(store.players_own) ? store.players_own : [];
        var opp = Array.isArray(store.players_opp) ? store.players_opp : [];
        var meta = store.meta && typeof store.meta === 'object' ? store.meta : {};
        var teamName = String(meta.team_name || 'Team');
        var oppName = String(meta.opponent_name || 'Opponent');
        if (opp.length && oppName === teamName) {
            oppName = oppName + ' (Opp)';
        }

        // Padding (10px * 2) + border (2px) + scrollbar/rounding buffer (8px)
        var padX = 30;
        var colGap = 16;
        var availW = Math.max(180, window.innerWidth - 24);
        var grid = dd.querySelector('.oo-wowy-popover-grid');

        if (!own.length && !opp.length) {
            dd.style.width = '';
            dd.style.maxWidth = availW + 'px';
            dd.classList.remove('is-clamped');
            return;
        }

        var colOwnW = own.length ? measureTeamColumnWidth(span, teamName, own, fontSize) : 0;
        var colOppW = opp.length ? measureTeamColumnWidth(span, oppName, opp, fontSize) : 0;
        var targetW;
        var clamped = false;

        if (own.length && opp.length) {
            var sideBySideW = colOwnW + colOppW + colGap + padX;
            if (sideBySideW <= availW) {
                targetW = sideBySideW;
                if (grid) {
                    grid.classList.add('oo-wowy-cols-2');
                    grid.classList.remove('oo-wowy-cols-1');
                    grid.style.setProperty('--oo-wowy-col-1', colOwnW + 'px');
                    grid.style.setProperty('--oo-wowy-col-2', colOppW + 'px');
                }
            } else {
                var stackedW = Math.max(colOwnW, colOppW) + padX;
                targetW = Math.min(stackedW, availW);
                clamped = stackedW > availW;
                if (grid) {
                    grid.classList.add('oo-wowy-cols-1');
                    grid.classList.remove('oo-wowy-cols-2');
                    grid.style.removeProperty('--oo-wowy-col-1');
                    grid.style.removeProperty('--oo-wowy-col-2');
                }
            }
        } else {
            var singleColW = Math.max(colOwnW, colOppW);
            var singleW = singleColW + padX;
            targetW = Math.min(singleW, availW);
            clamped = singleW > availW;
        }

        dd.style.width = Math.ceil(targetW) + 'px';
        dd.style.maxWidth = availW + 'px';
        dd.classList.toggle('is-clamped', clamped);
    }

    function sizeWowyPicker(scopeStore) {
        if (scopeStore !== undefined) {
            _lastScope = scopeStore;
        }
        var wrap = document.getElementById('oo-wowy-players-wrap');
        if (!wrap) {
            return null;
        }
        var store = _lastScope && typeof _lastScope === 'object' ? _lastScope : {};
        var own = Array.isArray(store.players_own) ? store.players_own : [];
        var opp = Array.isArray(store.players_opp) ? store.players_opp : [];
        var labels = [];
        own.concat(opp).forEach(function (item) {
            if (item && item.label) {
                labels.push(String(item.label));
            }
        });

        var isNarrow = window.innerWidth <= 768;
        var fontFamily = window.getComputedStyle(document.body).fontFamily || 'sans-serif';
        var span = getMeasureSpan();
        span.style.fontFamily = fontFamily;
        var triggerFontSize = isNarrow ? '16px' : '12px';

        var targetInputW;
        if (labels.length > 0) {
            var widest = 0;
            for (var i = 0; i < labels.length; i += 1) {
                var w = measureText(span, labels[i], triggerFontSize, '600');
                if (w > widest) {
                    widest = w;
                }
            }
            var pillW = Math.ceil(widest) + 30;
            targetInputW = 4 * pillW + 74;
        } else {
            var hasLoaded = Boolean(store.meta && store.meta.status);
            var placeholder = hasLoaded ? 'No players available' : 'Select 2 to 4 players...';
            targetInputW = Math.ceil(measureText(span, placeholder, triggerFontSize, '400')) + 56;
        }
        wrap.style.width = 'min(' + targetInputW + 'px, 100%)';

        // Dropdown checkboxes use Mantine xs font size (12px)
        sizeWowyDropdown(store, span, '12px');
        return null;
    }

    window.dash_clientside.wowy_picker.sizeWowyPicker = sizeWowyPicker;
    window.dash_clientside.wowy_picker._selected = [];

    document.addEventListener('click', function (event) {
        var target = event.target;
        if (!target || !target.closest) {
            return;
        }
        var btn = target.closest('#oo-wowy-trigger .oo-wowy-pill-remove, #oo-wowy-clear');
        if (!btn) {
            return;
        }
        event.preventDefault();
        event.stopPropagation();
        var current = Array.isArray(window.dash_clientside.wowy_picker._selected)
            ? window.dash_clientside.wowy_picker._selected
            : [];
        var next;
        if (btn.id === 'oo-wowy-clear') {
            next = [];
        } else {
            var removeTok = btn.getAttribute('data-token');
            next = current.filter(function (v) { return String(v) !== String(removeTok); });
        }
        if (window.dash_clientside && typeof window.dash_clientside.set_props === 'function') {
            window.dash_clientside.set_props('oo-wowy-players', {value: next});
        }
    }, true);

    document.addEventListener('keydown', function (event) {
        if (event.key === 'Escape') {
            var dd = document.querySelector('.oo-wowy-popover-dropdown');
            var trig = document.getElementById('oo-wowy-trigger');
            if (
                dd
                && trig
                && window.getComputedStyle(dd).display !== 'none'
                && (!event.target || !dd.contains(event.target))
            ) {
                trig.click();
            }
            return;
        }
        var target = event.target;
        if (!target || target.id !== 'oo-wowy-trigger') {
            return;
        }
        if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            target.click();
        }
    });

    document.addEventListener('pointerdown', function (event) {
        var target = event && event.target;
        if (!target || !target.closest || !target.closest('#oo-wowy-trigger')) {
            return;
        }
        window.requestAnimationFrame(function () { sizeWowyPicker(); });
        window.setTimeout(function () { sizeWowyPicker(); }, 50);
    }, true);

    window.addEventListener('resize', function () {
        if (_resizeRaf) {
            window.cancelAnimationFrame(_resizeRaf);
        }
        _resizeRaf = window.requestAnimationFrame(function () {
            _resizeRaf = 0;
            sizeWowyPicker();
        });
    });

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', function () { sizeWowyPicker(); });
    } else {
        sizeWowyPicker();
    }
})();
