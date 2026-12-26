/* Unified fetch wrapper for Dash 401 auth redirects, bounded Home/Game poll
 * timeouts, hidden-tab tick blocking, and optional X-Poll-* header forwarding.
 */
(function () {
    window.dash_clientside = window.dash_clientside || {};
    if (window.dash_clientside.__splashboardFetchInstalled || !window.fetch) {
        return;
    }
    window.dash_clientside.__splashboardFetchInstalled = true;

    var original = window.fetch;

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

    function getGuard() {
        return window.dash_clientside && window.dash_clientside.poll_guard;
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

    function parseTargetUrl(input) {
        var raw = typeof input === 'string' ? input : (input && input.url) || '';
        try {
            var parsed = new URL(raw, window.location.href);
            return {
                sameOrigin: parsed.origin === window.location.origin,
                path: parsed.pathname
            };
        } catch (_err) {
            return {
                sameOrigin: false,
                path: raw
            };
        }
    }

    function findPropValue(list, id, property) {
        if (!Array.isArray(list)) {
            return null;
        }
        var i;
        for (i = 0; i < list.length; i += 1) {
            var item = list[i];
            if (item && item.id === id && item.property === property) {
                return item.value;
            }
        }
        return null;
    }

    function classifyPayload(curPath, payload) {
        if (!payload || typeof payload !== 'object') {
            return null;
        }
        var output = String(payload.output || '');
        if (output.indexOf('pane-lineup.children') !== -1 || output.indexOf('pane-report.children') !== -1) {
            return null;
        }
        var changed = Array.isArray(payload.changedPropIds) ? payload.changedPropIds : [];
        var inputs = Array.isArray(payload.inputs) ? payload.inputs : [];
        var state = Array.isArray(payload.state) ? payload.state : [];

        if (curPath === '/') {
            if (changed.length === 1 && changed[0] === 'home-interval.n_intervals') {
                return {
                    kind: 'home',
                    isMount: false,
                    intervalId: 'home-interval',
                    nIntervals: findPropValue(inputs, 'home-interval', 'n_intervals'),
                    expectedIntervalMs: null
                };
            }
            var homeN = findPropValue(inputs, 'home-interval', 'n_intervals');
            if (
                (changed.length === 0 && homeN === 0)
                || changed.indexOf('home-scope-store.data') !== -1
            ) {
                return {
                    kind: 'home',
                    isMount: true,
                    intervalId: 'home-interval',
                    nIntervals: homeN,
                    expectedIntervalMs: null
                };
            }
            return null;
        }

        if (curPath.indexOf('/game/') === 0) {
            var gameN = findPropValue(inputs, 'interval-component', 'n_intervals');
            var gameInterval = findPropValue(state, 'interval-component', 'interval');
            if (changed.length === 1 && changed[0] === 'interval-component.n_intervals') {
                return {
                    kind: 'game',
                    isMount: false,
                    intervalId: 'interval-component',
                    nIntervals: gameN,
                    expectedIntervalMs: gameInterval
                };
            }
            if (
                output.indexOf('interval-component.interval') !== -1
                && (
                    (changed.length === 0 && gameN === 0)
                    || changed.indexOf('game_id.children') !== -1
                    || changed.indexOf('game_league.children') !== -1
                )
            ) {
                return {
                    kind: 'game',
                    isMount: true,
                    intervalId: 'interval-component',
                    nIntervals: gameN,
                    expectedIntervalMs: gameInterval
                };
            }
            return null;
        }

        return null;
    }

    function mergeHeaders(input, init, extra) {
        var headers = new Headers((input && input.headers) || undefined);
        if (init && init.headers) {
            var initHeaders = new Headers(init.headers);
            initHeaders.forEach(function (val, key) {
                headers.set(key, val);
            });
        }
        var keys = Object.keys(extra);
        var i;
        for (i = 0; i < keys.length; i += 1) {
            headers.set(keys[i], extra[keys[i]]);
        }
        return headers;
    }

    function inspectJsonResponse(data, reqOutput) {
        if (!data || typeof data !== 'object' || !data.response || typeof data.response !== 'object') {
            return;
        }
        var guard = getGuard();
        var resp = data.response;
        var nextInterval = null;
        if (resp['interval-component'] && typeof resp['interval-component'].interval === 'number') {
            nextInterval = resp['interval-component'].interval;
        } else if (
            reqOutput === 'interval-component.interval'
            && resp.props
            && typeof resp.props.interval === 'number'
        ) {
            nextInterval = resp.props.interval;
        }
        if (nextInterval !== null && guard && typeof guard.setExpectedInterval === 'function') {
            guard.setExpectedInterval(nextInterval);
        }

        var hasDisabledProp = Boolean(
            (resp['home-interval'] && Object.prototype.hasOwnProperty.call(resp['home-interval'], 'disabled'))
            || (resp['interval-component'] && Object.prototype.hasOwnProperty.call(resp['interval-component'], 'disabled'))
            || (
                (reqOutput === 'interval-component.disabled' || reqOutput === 'home-interval.disabled')
                && resp.props
                && Object.prototype.hasOwnProperty.call(resp.props, 'disabled')
            )
        );
        if (hasDisabledProp && document.hidden) {
            window.setTimeout(function () {
                var pg = getGuard();
                if (document.hidden && pg && typeof pg.syncVisibility === 'function') {
                    pg.syncVisibility();
                }
            }, 0);
        }
    }

    function handleAuthRedirect() {
        var guard = getGuard();
        if (guard && typeof guard.onAuthRedirect === 'function') {
            guard.onAuthRedirect();
        }
        var next = window.location.pathname + window.location.search;
        window.location.assign('/login?next=' + encodeURIComponent(next));
        return new Promise(function () {});
    }

    window.fetch = function (input, init) {
        var target = parseTargetUrl(input);
        var method = String((init && init.method) || (input && input.method) || 'GET').toUpperCase();
        var curPath = normalizePath(window.location.pathname);
        var isPollingPage = curPath === '/' || curPath.indexOf('/game/') === 0;
        var isDashUpdate = (
            target.sameOrigin
            && method === 'POST'
            && target.path === '/_dash-update-component'
            && isPollingPage
        );

        var payload = null;
        if (isDashUpdate && init && typeof init.body === 'string') {
            try {
                payload = JSON.parse(init.body);
            } catch (_err) {
                payload = null;
            }
        }
        var reqOutput = payload ? String(payload.output || '') : '';
        var classification = payload ? classifyPayload(curPath, payload) : null;
        var guard = getGuard();

        if (classification && !classification.isMount && document.hidden) {
            if (window.dash_clientside && typeof window.dash_clientside.set_props === 'function') {
                try {
                    window.dash_clientside.set_props(classification.intervalId, {disabled: true});
                } catch (_err) {
                    // Interval not mounted.
                }
            }
            if (guard && typeof guard.recordHiddenPause === 'function') {
                guard.recordHiddenPause(classification.kind);
            }
            return Promise.reject(makeAbortError());
        }

        if (!classification || !guard || typeof guard.beforePollDispatch !== 'function') {
            return original.apply(this, arguments).then(function (response) {
                if (response && response.status === 401 && target.sameOrigin && target.path.indexOf('/_dash-') === 0) {
                    return handleAuthRedirect();
                }
                if (isDashUpdate && response && response.status === 200) {
                    var pg = getGuard();
                    if (pg && typeof pg.onMetaHeaders === 'function') {
                        pg.onMetaHeaders(response.headers, {isPoll: false});
                    }
                    if (typeof response.json === 'function') {
                        var origJson = response.json.bind(response);
                        response.json = function () {
                            return origJson().then(function (data) {
                                inspectJsonResponse(data, reqOutput);
                                return data;
                            });
                        };
                    }
                }
                return response;
            });
        }

        var dispatch = guard.beforePollDispatch(curPath, {
            kind: classification.kind,
            isMount: classification.isMount,
            nIntervals: typeof classification.nIntervals === 'number' ? classification.nIntervals : null,
            expectedIntervalMs: typeof classification.expectedIntervalMs === 'number' ? classification.expectedIntervalMs : null
        });
        var nextInit = {};
        if (init && typeof init === 'object') {
            var initKeys = Object.keys(init);
            var idx;
            for (idx = 0; idx < initKeys.length; idx += 1) {
                nextInit[initKeys[idx]] = init[initKeys[idx]];
            }
        }
        nextInit.headers = mergeHeaders(input, init, dispatch.headers);

        var controller = new AbortController();
        var extSignal = init && init.signal;
        var onExtAbort = null;
        var abortTimer = null;
        var settled = false;
        var startMono = nowMono();
        var startWall = Date.now();

        function clearTimersAndSignal() {
            if (abortTimer !== null) {
                window.clearTimeout(abortTimer);
                abortTimer = null;
            }
            if (extSignal && onExtAbort) {
                extSignal.removeEventListener('abort', onExtAbort);
                onExtAbort = null;
            }
        }

        function settleOnce(outcome) {
            if (settled) {
                return;
            }
            settled = true;
            clearTimersAndSignal();
            var pg = getGuard();
            if (pg && typeof pg.onPollSettled === 'function') {
                pg.onPollSettled(dispatch.token, outcome);
            }
        }

        if (extSignal) {
            if (extSignal.aborted) {
                controller.__splashboardAbortReason = 'external_signal';
                controller.abort(extSignal.reason);
            } else {
                onExtAbort = function () {
                    controller.__splashboardAbortReason = 'external_signal';
                    controller.abort(extSignal.reason);
                };
                extSignal.addEventListener('abort', onExtAbort, {once: true});
            }
        }

        nextInit.signal = controller.signal;
        abortTimer = window.setTimeout(function () {
            abortTimer = null;
            if (!controller.signal.aborted) {
                controller.__splashboardAbortReason = 'timeout';
                controller.abort(makeAbortError());
            }
        }, dispatch.timeoutMs);

        if (typeof guard.registerController === 'function') {
            guard.registerController(dispatch.token, controller, {
                epoch: dispatch.epoch,
                deadlineMono: startMono + dispatch.timeoutMs,
                deadlineWall: startWall + dispatch.timeoutMs,
                startedHidden: Boolean(document.hidden),
                pg: classification.kind,
                seq: parseStrictSeq(dispatch.headers['X-Poll-Seq'])
            });
        }

        function parseStrictSeq(val) {
            var n = parseInt(String(val || '0'), 10);
            return isFinite(n) && n >= 0 ? n : 0;
        }

        function elapsedMs() {
            return Math.max(
                Math.max(0, nowMono() - startMono),
                Math.max(0, Date.now() - startWall)
            );
        }

        return original.call(this, input, nextInit).then(function (response) {
            if (response && response.status === 401 && target.sameOrigin && target.path.indexOf('/_dash-') === 0) {
                clearTimersAndSignal();
                settled = true;
                return handleAuthRedirect();
            }
            if (!response || response.status !== 200) {
                settleOnce({
                    status: response ? response.status : 0,
                    ok: false,
                    aborted: false,
                    abortReason: null,
                    bodyError: false,
                    headers: response ? response.headers : null,
                    ms: elapsedMs()
                });
                return response;
            }

            if (typeof response.json === 'function') {
                var origJson = response.json.bind(response);
                response.json = function () {
                    return origJson().then(
                        function (data) {
                            inspectJsonResponse(data, reqOutput);
                            settleOnce({
                                status: 200,
                                ok: true,
                                aborted: false,
                                abortReason: null,
                                bodyError: false,
                                headers: response.headers,
                                ms: elapsedMs()
                            });
                            return data;
                        },
                        function (err) {
                            var reason = controller.__splashboardAbortReason || null;
                            var aborted = Boolean(controller.signal.aborted || (err && err.name === 'AbortError'));
                            settleOnce({
                                status: aborted ? 0 : 200,
                                ok: false,
                                aborted: aborted,
                                abortReason: aborted ? (reason || 'timeout') : null,
                                bodyError: !aborted,
                                headers: response.headers,
                                ms: elapsedMs()
                            });
                            throw aborted && reason ? makeAbortError() : err;
                        }
                    );
                };
            }
            if (typeof response.text === 'function') {
                var origText = response.text.bind(response);
                response.text = function () {
                    return origText().then(
                        function (txt) {
                            settleOnce({
                                status: 200,
                                ok: true,
                                aborted: false,
                                abortReason: null,
                                bodyError: false,
                                headers: response.headers,
                                ms: elapsedMs()
                            });
                            return txt;
                        },
                        function (err) {
                            var reason = controller.__splashboardAbortReason || null;
                            var aborted = Boolean(controller.signal.aborted || (err && err.name === 'AbortError'));
                            settleOnce({
                                status: aborted ? 0 : 200,
                                ok: false,
                                aborted: aborted,
                                abortReason: aborted ? (reason || 'timeout') : null,
                                bodyError: !aborted,
                                headers: response.headers,
                                ms: elapsedMs()
                            });
                            throw aborted && reason ? makeAbortError() : err;
                        }
                    );
                };
            }
            return response;
        }, function (err) {
            var reason = controller.__splashboardAbortReason || null;
            var aborted = Boolean(controller.signal.aborted || (err && err.name === 'AbortError') || reason);
            settleOnce({
                status: 0,
                ok: false,
                aborted: aborted,
                abortReason: aborted ? (reason || 'timeout') : null,
                bodyError: false,
                headers: null,
                ms: elapsedMs()
            });
            if (aborted) {
                throw makeAbortError();
            }
            throw err;
        });
    };
}());
