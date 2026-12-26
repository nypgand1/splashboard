/* Client polling controller, visibility pause, wake scheduler, inline notices,
 * and bounded in-memory diagnostics for Home (/) and Game (/game/*).
 */
(function () {
    window.dash_clientside = window.dash_clientside || {};

    var DEFAULTS = {
        GAME_TIMEOUT_MS: 15000,
        GAME_COLD_TIMEOUT_MS: 30000,
        HOME_TIMEOUT_MS: 45000,
        WATCHDOG_FLOOR_MS: 75000,
        POST_WAKE_GRACE_MS: 35000,
        STALL_ESCALATE_MS: 120000,
        WAKE_DEBOUNCE_MS: 400,
        WAKE_COOLDOWN_MS: 5000,
        ONLINE_JITTER_MAX_MS: 1500,
        BACKOFF_STEPS_MS: [35000, 70000, 120000],
        RING_MAX_ENTRIES: 80
    };

    var NON_FAILURE_ABORTS = {
        route_change: true,
        wake_stale_inflight: true,
        auth_401: true,
        hidden_pause: true,
        external_signal: true
    };

    var NON_LIVE_BANNER_RE = /\b(FINISHED|CONFIRMED|PENDING|ABOUT_TO_START|WARM_UP|ON_PITCH|SCHEDULED|CANCELLED|ABANDONED)\b/i;
    var LAST_UPDATE_RE = /Last Update:\s*(?!—)\S/;
    var DIGITS_RE = /^[0-9]+$/;

    function generateTabId() {
        var bytes;
        var out = '';
        var i;
        try {
            if (window.crypto && typeof window.crypto.getRandomValues === 'function') {
                bytes = new Uint8Array(4);
                window.crypto.getRandomValues(bytes);
                for (i = 0; i < bytes.length; i += 1) {
                    out += ('0' + bytes[i].toString(16)).slice(-2);
                }
                return out;
            }
        } catch (_err) {
            // Fall through to Math.random()
        }
        for (i = 0; i < 8; i += 1) {
            out += Math.floor(Math.random() * 16).toString(16);
        }
        return out;
    }

    function nowMono() {
        if (window.performance && typeof window.performance.now === 'function') {
            return window.performance.now();
        }
        return Date.now();
    }

    function normalizePath(pathname) {
        var pageNav = window.dash_clientside && window.dash_clientside.page_nav;
        if (pageNav && typeof pageNav.normalizeNavPath === 'function') {
            return pageNav.normalizeNavPath(pathname);
        }
        var path = typeof pathname === 'string' && pathname ? pathname : window.location.pathname;
        if (!path) {
            path = '/';
        }
        if (path.length > 1 && path.charAt(path.length - 1) === '/') {
            path = path.slice(0, -1);
        }
        return path;
    }

    function getRouteTarget(pathname) {
        var path = normalizePath(pathname);
        if (path === '/') {
            return {
                pg: 'home',
                intervalId: 'home-interval',
                attr: 'data-home-poll-active',
                slotId: 'home-poll-status'
            };
        }
        if (path.indexOf('/game/') === 0) {
            return {
                pg: 'game',
                intervalId: 'interval-component',
                attr: 'data-game-poll-active',
                slotId: 'game-poll-status'
            };
        }
        return null;
    }

    function isTargetPollActive(target) {
        if (!target) {
            return false;
        }
        if (!document.body) {
            return true;
        }
        return document.body.getAttribute(target.attr) !== '0';
    }

    function makeAbortError() {
        try {
            return new DOMException('Poll aborted', 'AbortError');
        } catch (_err) {
            var err = new Error('Poll aborted');
            err.name = 'AbortError';
            return err;
        }
    }

    function parseStrictInt(raw) {
        if (raw === null || raw === undefined) {
            return null;
        }
        var text = String(raw).trim();
        if (!DIGITS_RE.test(text)) {
            return null;
        }
        var num = parseInt(text, 10);
        return isFinite(num) ? num : null;
    }

    function elapsedSince(refMono, refWall) {
        var monoDelta = refMono > 0 ? Math.max(0, nowMono() - refMono) : 0;
        var wallDelta = refWall > 0 ? Math.max(0, Date.now() - refWall) : 0;
        return Math.max(monoDelta, wallDelta);
    }

    function cloneEntry(entry) {
        return {
            ts: entry.ts,
            ev: entry.ev,
            pg: entry.pg,
            tab: entry.tab,
            seq: entry.seq,
            st: entry.st,
            ms: entry.ms,
            f: entry.f,
            r: entry.r
        };
    }

    var tabId = generateTabId();
    var entries = [];
    var currentPath = normalizePath(window.location.pathname);
    var routeEpoch = 1;
    var inFlightControllers = new Map();
    var authRedirecting = false;

    var routeEnteredMono = nowMono();
    var routeEnteredWall = Date.now();
    var consecFails = 0;
    var seq = 0;
    var lastKicked = 0;
    var lastSeenNIntervals = 0;
    var lastSuccessMono = 0;
    var lastSuccessWall = 0;
    var lastWakeMono = 0;
    var lastWakeWall = 0;
    var lastWakeExecutedMono = 0;
    var lastWakeExecutedWall = 0;
    var expectedIntervalMs = 35000;
    var hasSucceededSinceWake = false;
    var pendingReason = null;
    var lastOutcome = null;

    var metaPresent = false;
    var lastMeta = null;
    var snapAgeS = null;
    var lastMetaReceivedMono = 0;
    var lastMetaReceivedWall = 0;

    var stallAccumulatedMs = 0;
    var stallStartedMono = 0;
    var stallStartedWall = 0;
    var offlineSuppressed = false;
    var lastWatchdogKickMono = 0;
    var lastWatchdogKickWall = 0;
    var lastRenderedKey = '';
    var lastNoticeState = 'none';

    var wakeDebounceTimer = null;
    var wakeDebounceReason = null;
    var onlineJitterTimer = null;
    var watchdogTimer = null;

    function currentPg() {
        var target = getRouteTarget(currentPath);
        return target ? target.pg : null;
    }

    function pushEntry(ev, pg, entrySeq, st, ms, f, r) {
        var item = {
            ts: new Date(Date.now()).toISOString(),
            ev: ev,
            pg: pg || currentPg() || 'home',
            tab: tabId,
            seq: typeof entrySeq === 'number' && isFinite(entrySeq) ? Math.max(0, Math.floor(entrySeq)) : 0,
            st: typeof st === 'number' && isFinite(st) ? Math.floor(st) : 0,
            ms: typeof ms === 'number' && isFinite(ms) ? Math.max(0, Math.round(ms)) : 0,
            f: typeof f === 'number' && isFinite(f) ? Math.max(0, Math.floor(f)) : 0,
            r: r === undefined ? null : r
        };
        entries.push(item);
        if (entries.length > DEFAULTS.RING_MAX_ENTRIES) {
            entries = entries.slice(-DEFAULTS.RING_MAX_ENTRIES);
        }
    }

    function clearWakeTimers() {
        if (wakeDebounceTimer !== null) {
            window.clearTimeout(wakeDebounceTimer);
            wakeDebounceTimer = null;
        }
        wakeDebounceReason = null;
        if (onlineJitterTimer !== null) {
            window.clearTimeout(onlineJitterTimer);
            onlineJitterTimer = null;
        }
    }

    function abortEntry(entry, reason) {
        if (!entry || !entry.controller) {
            return;
        }
        entry.controller.__splashboardAbortReason = reason;
        try {
            entry.controller.abort(makeAbortError());
        } catch (_err) {
            // Ignore double-abort or legacy AbortController issues.
        }
    }

    function clearSlotNode(slotId) {
        if (!slotId) {
            return;
        }
        var slot = document.getElementById(slotId);
        if (slot) {
            while (slot.firstChild) {
                slot.removeChild(slot.firstChild);
            }
        }
    }

    function resetStallTimer() {
        stallAccumulatedMs = 0;
        stallStartedMono = 0;
        stallStartedWall = 0;
    }

    function pauseStallTimer() {
        if (stallStartedMono > 0) {
            stallAccumulatedMs += elapsedSince(stallStartedMono, stallStartedWall);
            stallStartedMono = 0;
            stallStartedWall = 0;
        }
    }

    function currentStallElapsedMs() {
        var extra = stallStartedMono > 0 ? elapsedSince(stallStartedMono, stallStartedWall) : 0;
        return stallAccumulatedMs + extra;
    }

    function silenceBaseline() {
        var bestMono = routeEnteredMono;
        var bestWall = routeEnteredWall;
        if (lastWakeMono >= bestMono) {
            bestMono = lastWakeMono;
            bestWall = lastWakeWall;
        }
        if (lastSuccessMono >= bestMono) {
            bestMono = lastSuccessMono;
            bestWall = lastSuccessWall;
        }
        return {mono: bestMono, wall: bestWall};
    }

    function silenceThresholdMs() {
        return Math.max(2 * expectedIntervalMs + 15000, DEFAULTS.WATCHDOG_FLOOR_MS);
    }

    function hasPriorData(target) {
        if (!target) {
            return false;
        }
        if (target.pg === 'home') {
            var homeStamp = document.getElementById('home-last-update');
            return LAST_UPDATE_RE.test((homeStamp && homeStamp.textContent) || '');
        }
        var wrap = document.getElementById('game-info-banner-wrap');
        if (wrap && wrap.querySelector('.game-info-banner')) {
            return true;
        }
        var visibleText = (document.body && document.body.innerText) || '';
        return LAST_UPDATE_RE.test(visibleText);
    }

    function isGameNonLiveStatus() {
        var pregame = document.getElementById('wrap-pregame');
        if (pregame && window.getComputedStyle(pregame).display !== 'none') {
            return true;
        }
        if (metaPresent && lastMeta && lastMeta.hasLive === 0) {
            return true;
        }
        var banner = document.querySelector('#game-info-banner-wrap .game-info-banner');
        if (banner && NON_LIVE_BANNER_RE.test(banner.textContent || '')) {
            return true;
        }
        return false;
    }

    function hasVisibleServerDelayedNode() {
        var nodes = document.querySelectorAll('.poll-server-delayed');
        var i;
        for (i = 0; i < nodes.length; i += 1) {
            var el = nodes[i];
            if (el.offsetParent !== null && window.getComputedStyle(el).display !== 'none') {
                return true;
            }
        }
        return false;
    }

    function recordStateChange(nextState, target) {
        if (nextState === lastNoticeState) {
            return;
        }
        lastNoticeState = nextState;
        if (target) {
            pushEntry('state_change', target.pg, seq, 0, 0, consecFails, nextState);
        }
    }

    function applyNoticeDom(slot, renderKey, modifierClass, text, showReload) {
        if (!slot) {
            return;
        }
        if (
            renderKey === lastRenderedKey
            && (renderKey === '' ? slot.childNodes.length === 0 : slot.childNodes.length > 0)
        ) {
            return;
        }
        lastRenderedKey = renderKey;
        while (slot.firstChild) {
            slot.removeChild(slot.firstChild);
        }
        if (!renderKey) {
            return;
        }
        var row = document.createElement('div');
        row.className = 'poll-status-line ' + modifierClass;
        var span = document.createElement('span');
        span.textContent = text;
        row.appendChild(span);
        if (showReload) {
            var btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'poll-reload-btn';
            btn.textContent = 'Reload page';
            btn.addEventListener('click', function () {
                window.location.reload();
            });
            row.appendChild(btn);
        }
        slot.appendChild(row);
    }

    function renderNotice() {
        var target = getRouteTarget(currentPath);
        if (!target) {
            lastRenderedKey = '';
            lastNoticeState = 'none';
            return;
        }
        var slot = document.getElementById(target.slotId);
        if (authRedirecting || !isTargetPollActive(target)) {
            if (slot) {
                applyNoticeDom(slot, '', '', '', false);
            } else {
                lastRenderedKey = '';
            }
            recordStateChange('none', target);
            return;
        }

        var base = silenceBaseline();
        var silenceMs = elapsedSince(base.mono, base.wall);
        var thresholdMs = silenceThresholdMs();
        var inStateA = !document.hidden && (consecFails >= 2 || silenceMs > thresholdMs);

        if (inStateA) {
            if (stallStartedMono === 0) {
                stallStartedMono = nowMono();
                stallStartedWall = Date.now();
            }
        } else if (consecFails < 2 && silenceMs <= thresholdMs) {
            resetStallTimer();
        }

        var prior = hasPriorData(target);

        if (navigator.onLine === false && !offlineSuppressed) {
            var offText = prior
                ? 'Offline — showing last update.'
                : 'Offline — waiting for connection.';
            applyNoticeDom(slot, 'offline:' + offText, 'poll-status-offline', offText, false);
            recordStateChange('offline', target);
            return;
        }

        if (inStateA) {
            var nonLive = target.pg === 'game' ? isGameNonLiveStatus() : false;
            var stallText = (prior && !nonLive)
                ? 'Connection issue — retrying...'
                : 'Update check stalled — retrying...';
            var escalated = consecFails >= 3 || currentStallElapsedMs() >= DEFAULTS.STALL_ESCALATE_MS;
            var key = 'stalled:' + stallText + ':' + (escalated ? '1' : '0');
            applyNoticeDom(slot, key, 'poll-status-stalled', stallText, escalated);
            recordStateChange(escalated ? 'stalled_escalated' : 'stalled', target);
            return;
        }

        if (hasVisibleServerDelayedNode()) {
            applyNoticeDom(slot, '', '', '', false);
            recordStateChange('server_delayed_dom', target);
            return;
        }

        if (metaPresent && lastMeta && lastMeta.delayed === 1) {
            var delayedText = 'Refresh delayed. Showing the last update.';
            applyNoticeDom(slot, 'delayed:' + delayedText, 'poll-status-stale', delayedText, false);
            recordStateChange('server_delayed_header', target);
            return;
        }

        if (metaPresent && lastMeta && lastMeta.hasLive === 1 && snapAgeS !== null && consecFails === 0) {
            var elapsedSinceMetaS = Math.floor(elapsedSince(lastMetaReceivedMono, lastMetaReceivedWall) / 1000);
            var effectiveAgeS = snapAgeS + elapsedSinceMetaS;
            var decayedCooldownS = Math.max(0, lastMeta.cooldownS - elapsedSinceMetaS);
            var elapsedSinceWakeMs = lastWakeMono > 0 ? elapsedSince(lastWakeMono, lastWakeWall) : Infinity;
            var wakeGraceMs = Math.max(DEFAULTS.POST_WAKE_GRACE_MS, lastMeta.cadenceS * 1000);
            var staleThresholdS = Math.max(120, 2 * lastMeta.cadenceS + 30);
            if (
                decayedCooldownS === 0
                && hasSucceededSinceWake
                && elapsedSinceWakeMs >= wakeGraceMs
                && effectiveAgeS > staleThresholdS
            ) {
                var minutes = Math.floor(effectiveAgeS / 60);
                var staleText = 'No live refresh for ' + String(minutes) + 'm (connection OK).';
                applyNoticeDom(slot, 'stale:' + String(minutes), 'poll-status-stale', staleText, false);
                recordStateChange('stale', target);
                return;
            }
        }

        applyNoticeDom(slot, '', '', '', false);
        recordStateChange('none', target);
    }

    function getDefaults() {
        return {
            GAME_TIMEOUT_MS: DEFAULTS.GAME_TIMEOUT_MS,
            GAME_COLD_TIMEOUT_MS: DEFAULTS.GAME_COLD_TIMEOUT_MS,
            HOME_TIMEOUT_MS: DEFAULTS.HOME_TIMEOUT_MS,
            WATCHDOG_FLOOR_MS: DEFAULTS.WATCHDOG_FLOOR_MS,
            POST_WAKE_GRACE_MS: DEFAULTS.POST_WAKE_GRACE_MS,
            STALL_ESCALATE_MS: DEFAULTS.STALL_ESCALATE_MS,
            WAKE_DEBOUNCE_MS: DEFAULTS.WAKE_DEBOUNCE_MS,
            WAKE_COOLDOWN_MS: DEFAULTS.WAKE_COOLDOWN_MS,
            ONLINE_JITTER_MAX_MS: DEFAULTS.ONLINE_JITTER_MAX_MS,
            BACKOFF_STEPS_MS: DEFAULTS.BACKOFF_STEPS_MS.slice(),
            RING_MAX_ENTRIES: DEFAULTS.RING_MAX_ENTRIES
        };
    }

    function getLog() {
        return {
            tab_id: tabId,
            entries: entries.slice(-DEFAULTS.RING_MAX_ENTRIES).map(cloneEntry)
        };
    }

    function onRouteChange(pathname) {
        var nextPath = normalizePath(pathname || window.location.pathname);
        if (nextPath === currentPath) {
            return;
        }
        var oldTarget = getRouteTarget(currentPath);
        if (oldTarget) {
            clearSlotNode(oldTarget.slotId);
        }
        currentPath = nextPath;
        routeEpoch += 1;

        var activeEntries = [];
        inFlightControllers.forEach(function (entry, token) {
            activeEntries.push({token: token, entry: entry});
        });
        inFlightControllers.clear();
        var i;
        for (i = 0; i < activeEntries.length; i += 1) {
            abortEntry(activeEntries[i].entry, 'route_change');
        }

        clearWakeTimers();

        routeEnteredMono = nowMono();
        routeEnteredWall = Date.now();
        consecFails = 0;
        seq = 0;
        lastKicked = 0;
        lastSeenNIntervals = 0;
        lastSuccessMono = 0;
        lastSuccessWall = 0;
        lastWakeMono = 0;
        lastWakeWall = 0;
        lastWakeExecutedMono = 0;
        lastWakeExecutedWall = 0;
        expectedIntervalMs = 35000;
        hasSucceededSinceWake = false;
        pendingReason = null;
        lastOutcome = null;
        metaPresent = false;
        lastMeta = null;
        snapAgeS = null;
        lastMetaReceivedMono = 0;
        lastMetaReceivedWall = 0;
        resetStallTimer();
        offlineSuppressed = false;
        lastWatchdogKickMono = 0;
        lastWatchdogKickWall = 0;
        lastRenderedKey = '';
        lastNoticeState = 'none';

        var nextTarget = getRouteTarget(nextPath);
        if (nextTarget && nextTarget.pg === 'game' && document.body) {
            document.body.removeAttribute('data-game-poll-active');
        }
        if (nextTarget) {
            clearSlotNode(nextTarget.slotId);
        }
        pushEntry('route_change', nextTarget ? nextTarget.pg : 'home', 0, 0, 0, 0, 'route_change');
    }

    function beforePollDispatch(pathname, meta) {
        onRouteChange(pathname);
        var kind = (meta && meta.kind) || currentPg() || 'home';
        var isMount = Boolean(meta && meta.isMount);
        seq += 1;
        if (meta && typeof meta.nIntervals === 'number' && isFinite(meta.nIntervals)) {
            if (meta.nIntervals > lastSeenNIntervals) {
                lastSeenNIntervals = meta.nIntervals;
            }
        }
        if (
            meta
            && typeof meta.expectedIntervalMs === 'number'
            && isFinite(meta.expectedIntervalMs)
            && meta.expectedIntervalMs > 0
        ) {
            expectedIntervalMs = meta.expectedIntervalMs;
        }
        var reason;
        if (isMount) {
            reason = 'mount';
        } else if (pendingReason) {
            reason = pendingReason;
            pendingReason = null;
        } else if (lastOutcome === 'timeout') {
            reason = 'timeout';
        } else if (lastOutcome === 'error') {
            reason = 'error';
        } else {
            reason = 'normal';
        }
        var timeoutMs;
        if (kind === 'home') {
            timeoutMs = DEFAULTS.HOME_TIMEOUT_MS;
        } else {
            timeoutMs = (isMount || !hasSucceededSinceWake)
                ? DEFAULTS.GAME_COLD_TIMEOUT_MS
                : DEFAULTS.GAME_TIMEOUT_MS;
        }
        if (reason !== 'normal' || consecFails > 0) {
            pushEntry('req_start', kind, seq, 0, 0, consecFails, reason);
        }
        return {
            token: String(routeEpoch) + ':' + String(seq),
            epoch: routeEpoch,
            timeoutMs: timeoutMs,
            headers: {
                'X-Poll-Tab': tabId,
                'X-Poll-Seq': String(seq),
                'X-Poll-Reason': reason,
                'X-Poll-Fails': String(consecFails)
            }
        };
    }

    function registerController(token, controller, meta) {
        inFlightControllers.set(token, {
            controller: controller,
            epoch: meta && typeof meta.epoch === 'number' ? meta.epoch : routeEpoch,
            deadlineMono: meta && typeof meta.deadlineMono === 'number' ? meta.deadlineMono : (nowMono() + DEFAULTS.HOME_TIMEOUT_MS),
            deadlineWall: meta && typeof meta.deadlineWall === 'number' ? meta.deadlineWall : (Date.now() + DEFAULTS.HOME_TIMEOUT_MS),
            startedHidden: Boolean(meta && meta.startedHidden),
            pg: (meta && meta.pg) || currentPg() || 'home',
            seq: (meta && typeof meta.seq === 'number') ? meta.seq : seq
        });
    }

    function setExpectedInterval(ms) {
        if (typeof ms === 'number' && isFinite(ms) && ms > 0) {
            expectedIntervalMs = ms;
        }
    }

    function recordHiddenPause(kind) {
        pushEntry('req_abort', kind || currentPg() || 'home', 0, 0, 0, consecFails, 'hidden_pause');
    }

    function onMetaHeaders(headers, opts) {
        var isPoll = Boolean(opts && opts.isPoll);
        if (!headers || typeof headers.get !== 'function') {
            if (isPoll) {
                metaPresent = false;
                lastMeta = null;
                snapAgeS = null;
                lastMetaReceivedMono = 0;
                lastMetaReceivedWall = 0;
                renderNotice();
            }
            return;
        }
        var rawHasLive = headers.get('X-Poll-Has-Live');
        var rawSnapAge = headers.get('X-Poll-Snap-Age-S');
        var rawCadence = headers.get('X-Poll-Cadence-S');
        var rawCooldown = headers.get('X-Poll-Cooldown-S');
        var rawDelayed = headers.get('X-Poll-Delayed');
        var anyPresent = (
            rawHasLive !== null
            || rawSnapAge !== null
            || rawCadence !== null
            || rawCooldown !== null
            || rawDelayed !== null
        );
        if (!anyPresent) {
            if (isPoll) {
                metaPresent = false;
                lastMeta = null;
                snapAgeS = null;
                lastMetaReceivedMono = 0;
                lastMetaReceivedWall = 0;
                renderNotice();
            }
            return;
        }
        var parsedCadence = parseStrictInt(rawCadence);
        var parsedCooldown = parseStrictInt(rawCooldown);
        var parsedSnapAge = parseStrictInt(rawSnapAge);
        metaPresent = true;
        lastMeta = {
            hasLive: String(rawHasLive || '').trim() === '1' ? 1 : 0,
            cadenceS: (parsedCadence !== null && parsedCadence >= 1) ? parsedCadence : 35,
            cooldownS: (parsedCooldown !== null && parsedCooldown >= 0) ? parsedCooldown : 0,
            delayed: String(rawDelayed || '').trim() === '1' ? 1 : 0
        };
        snapAgeS = parsedSnapAge;
        lastMetaReceivedMono = nowMono();
        lastMetaReceivedWall = Date.now();
        renderNotice();
    }

    function onPollSettled(token, outcome) {
        var entry = inFlightControllers.get(token);
        if (entry) {
            inFlightControllers.delete(token);
        }
        var tokenEpoch = entry ? entry.epoch : parseInt(String(token || '').split(':')[0], 10);
        if (tokenEpoch !== routeEpoch) {
            return;
        }
        var pg = (entry && entry.pg) || currentPg() || 'home';
        var entrySeq = (entry && entry.seq) || 0;
        var st = (outcome && typeof outcome.status === 'number') ? outcome.status : 0;
        var ms = (outcome && typeof outcome.ms === 'number') ? outcome.ms : 0;
        var aborted = Boolean(outcome && outcome.aborted);
        var abortReason = (outcome && outcome.abortReason) || null;
        var bodyError = Boolean(outcome && outcome.bodyError);

        if (aborted && abortReason && NON_FAILURE_ABORTS[abortReason]) {
            pushEntry('req_abort', pg, entrySeq, st, ms, consecFails, abortReason);
            return;
        }
        if (st === 200 && !bodyError && !aborted) {
            consecFails = 0;
            lastOutcome = null;
            lastSuccessMono = nowMono();
            lastSuccessWall = Date.now();
            hasSucceededSinceWake = true;
            offlineSuppressed = true;
            resetStallTimer();
            lastWatchdogKickMono = 0;
            lastWatchdogKickWall = 0;
            pushEntry('req_ok', pg, entrySeq, 200, ms, 0, null);
            onMetaHeaders(outcome && outcome.headers ? outcome.headers : null, {isPoll: true});
            renderNotice();
            return;
        }

        consecFails += 1;
        var isTimeout = aborted && abortReason === 'timeout';
        lastOutcome = isTimeout ? 'timeout' : 'error';
        if (navigator.onLine === false) {
            offlineSuppressed = false;
        }
        pushEntry(
            isTimeout ? 'req_abort' : 'req_error',
            pg,
            entrySeq,
            st,
            ms,
            consecFails,
            isTimeout ? 'timeout' : 'error'
        );
        renderNotice();
    }

    function onAuthRedirect() {
        authRedirecting = true;
        clearWakeTimers();
        if (watchdogTimer !== null) {
            window.clearInterval(watchdogTimer);
            watchdogTimer = null;
        }
        var activeEntries = [];
        inFlightControllers.forEach(function (entry) {
            activeEntries.push(entry);
        });
        inFlightControllers.clear();
        var i;
        for (i = 0; i < activeEntries.length; i += 1) {
            abortEntry(activeEntries[i], 'auth_401');
        }
        var target = getRouteTarget(currentPath);
        if (target) {
            clearSlotNode(target.slotId);
        }
        lastRenderedKey = '';
        lastNoticeState = 'none';
        pushEntry('auth_401_redirect', target ? target.pg : 'home', seq, 401, 0, consecFails, 'auth_401');
    }

    function syncVisibility() {
        if (!window.dash_clientside || typeof window.dash_clientside.set_props !== 'function') {
            return;
        }
        var target = getRouteTarget(currentPath);
        if (!target) {
            return;
        }
        var disabled = Boolean(document.hidden) || !isTargetPollActive(target);
        try {
            window.dash_clientside.set_props(target.intervalId, {disabled: disabled});
        } catch (_err) {
            // Interval is not mounted yet.
        }
    }

    function kickInterval(target, reason) {
        if (!window.dash_clientside || typeof window.dash_clientside.set_props !== 'function') {
            return;
        }
        var nextN = Math.max(lastSeenNIntervals + 1, lastKicked + 1, 1);
        pendingReason = reason;
        lastKicked = nextN;
        try {
            window.dash_clientside.set_props(target.intervalId, {n_intervals: nextN});
        } catch (_err) {
            pendingReason = null;
        }
    }

    function executeWake(reason) {
        onRouteChange(window.location.pathname);
        var target = getRouteTarget(currentPath);
        if (document.hidden || authRedirecting || !target || !isTargetPollActive(target)) {
            return;
        }
        if (lastWakeExecutedMono > 0 && elapsedSince(lastWakeExecutedMono, lastWakeExecutedWall) < DEFAULTS.WAKE_COOLDOWN_MS) {
            return;
        }
        lastWakeExecutedMono = nowMono();
        lastWakeExecutedWall = Date.now();
        lastWakeMono = lastWakeExecutedMono;
        lastWakeWall = lastWakeExecutedWall;
        hasSucceededSinceWake = false;

        var base = silenceBaseline();
        var silenceMs = elapsedSince(base.mono, base.wall);
        if (consecFails >= 2 || silenceMs > silenceThresholdMs()) {
            if (stallStartedMono === 0) {
                stallStartedMono = lastWakeExecutedMono;
                stallStartedWall = lastWakeExecutedWall;
            }
        }

        pushEntry('wake_event', target.pg, seq, 0, 0, consecFails, reason);
        syncVisibility();

        var mNow = nowMono();
        var wNow = Date.now();
        var staleTokens = [];
        inFlightControllers.forEach(function (entry, token) {
            if (mNow >= entry.deadlineMono || wNow >= entry.deadlineWall) {
                staleTokens.push({token: token, entry: entry});
            }
        });
        var i;
        for (i = 0; i < staleTokens.length; i += 1) {
            inFlightControllers.delete(staleTokens[i].token);
            abortEntry(staleTokens[i].entry, 'wake_stale_inflight');
        }

        if (
            inFlightControllers.size === 0
            && (lastSuccessMono === 0 || elapsedSince(lastSuccessMono, lastSuccessWall) >= expectedIntervalMs)
        ) {
            kickInterval(target, reason);
        }
        renderNotice();
    }

    function scheduleWake(reason) {
        wakeDebounceReason = reason;
        if (wakeDebounceTimer !== null) {
            window.clearTimeout(wakeDebounceTimer);
        }
        wakeDebounceTimer = window.setTimeout(function () {
            var chosen = wakeDebounceReason || reason;
            wakeDebounceTimer = null;
            wakeDebounceReason = null;
            executeWake(chosen);
        }, DEFAULTS.WAKE_DEBOUNCE_MS);
    }

    function onWatchdogTick() {
        onRouteChange(window.location.pathname);
        if (document.hidden || authRedirecting) {
            return;
        }
        var target = getRouteTarget(currentPath);
        if (!target || !isTargetPollActive(target)) {
            renderNotice();
            return;
        }
        var mNow = nowMono();
        var wNow = Date.now();
        var expired = [];
        inFlightControllers.forEach(function (entry, token) {
            if (wNow >= entry.deadlineWall && mNow < entry.deadlineMono) {
                expired.push(entry);
            }
        });
        var i;
        for (i = 0; i < expired.length; i += 1) {
            abortEntry(expired[i], 'timeout');
        }

        var base = silenceBaseline();
        var silenceMs = elapsedSince(base.mono, base.wall);
        var thresholdMs = silenceThresholdMs();
        if (silenceMs > thresholdMs && inFlightControllers.size === 0) {
            var idx = consecFails <= 1 ? 0 : (consecFails === 2 ? 1 : 2);
            var backoffMs = DEFAULTS.BACKOFF_STEPS_MS[idx];
            var canKick = (
                lastWatchdogKickMono === 0
                || elapsedSince(lastWatchdogKickMono, lastWatchdogKickWall) >= backoffMs
            );
            if (canKick) {
                lastWatchdogKickMono = nowMono();
                lastWatchdogKickWall = Date.now();
                kickInterval(target, 'watchdog');
                pushEntry('watchdog_kick', target.pg, lastKicked, 0, Math.round(silenceMs), consecFails, 'watchdog');
            }
        }
        renderNotice();
    }

    document.addEventListener('visibilitychange', function () {
        onRouteChange(window.location.pathname);
        if (document.hidden) {
            syncVisibility();
            clearWakeTimers();
            pauseStallTimer();
        } else {
            scheduleWake('wake_visible');
        }
    });

    window.addEventListener('pageshow', function (event) {
        if (event && event.persisted === true) {
            scheduleWake('wake_pageshow');
        }
    });

    window.addEventListener('focus', function () {
        onRouteChange(window.location.pathname);
        if (!document.hidden && lastSuccessMono > 0 && elapsedSince(lastSuccessMono, lastSuccessWall) >= expectedIntervalMs) {
            scheduleWake('wake_focus');
        }
    });

    window.addEventListener('online', function () {
        renderNotice();
        if (onlineJitterTimer !== null) {
            window.clearTimeout(onlineJitterTimer);
        }
        var jitterMs = Math.floor(Math.random() * DEFAULTS.ONLINE_JITTER_MAX_MS);
        onlineJitterTimer = window.setTimeout(function () {
            onlineJitterTimer = null;
            scheduleWake('wake_online');
        }, jitterMs);
    });

    window.addEventListener('offline', function () {
        offlineSuppressed = false;
        renderNotice();
    });

    watchdogTimer = window.setInterval(onWatchdogTick, 1000);

    window.dash_clientside.poll_guard = {
        getDefaults: getDefaults,
        getLog: getLog,
        onRouteChange: onRouteChange,
        beforePollDispatch: beforePollDispatch,
        registerController: registerController,
        setExpectedInterval: setExpectedInterval,
        recordHiddenPause: recordHiddenPause,
        onPollSettled: onPollSettled,
        onAuthRedirect: onAuthRedirect,
        onMetaHeaders: onMetaHeaders,
        syncVisibility: syncVisibility
    };
})();
