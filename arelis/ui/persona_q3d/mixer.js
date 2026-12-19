.pragma library
// mixer.js: clip choice, multi-clip chains, and quintic S-curve crossfades for Quick 3D.
// Pure logic, no Qt objects: Mixer.qml samples the balsam Timelines at the times returned here.

var ALIAS = { talking: 'speaking', rest: 'idle', walk: 'walking', dance: 'dancing' };
var POOLS = {
    idle: [
        'v2_BreathingIdle', 'v2_BreathingIdle', 'v2_BreathingIdle', 'v2_BreathingIdle',
        'v2_HappyIdle', 'Idle', 'mx_Happy', 'mx_LookAround', 'mx_NeckStretching', 'mx_ArmStretching'
    ],
    listening: ['Listening', 'Listening', 'v2_ThoughtfulHeadNod', 'Agreeing'],
    thinking: ['mx_Thinking', 'mx_Thinking', 'mx_ThoughtfulHeadShake', 'v2_ThoughtfulHeadNod', 'v2_BreathingIdle'],
    speaking: ['Talking', 'Talking', 'Agreeing', 'mx_Thankful'],
    done: ['v2_HappyIdle', 'mx_Happy', 'v2_BreathingIdle'],
    walking: ['mx_FemaleWalk'],
    dancing: [
        'mx_SalsaDancing', 'mx_SalsaDancing1', 'mx_SalsaDancing2', 'mx_SalsaDancing3', 'mx_SalsaDancing4',
        'mx_HipHopDancing', 'mx_StepHipHopDance', 'mx_WaveHipHopDance', 'mx_SnakeHipHopDance',
        'mx_BootyHipHopDance', 'mx_LockingHipHopDance', 'mx_BellyDance', 'mx_MacarenaDance'
    ]
};
var IDLE_CHAINS = [
    ['mx_NeckStretching', 'mx_ArmStretching'],
    ['mx_LookAround', 'mx_Happy'],
    ['mx_Thinking', 'mx_ThoughtfulHeadShake'],
    ['mx_NeckStretching'],
    ['v2_HappyIdle']
];
var DANCE_SUITES = {
    salsa: ['mx_SalsaDancing', 'mx_SalsaDancing1', 'mx_SalsaDancing4', 'mx_SalsaDancing2', 'mx_SalsaDancing3'],
    hiphop: [
        'mx_StepHipHopDance', 'mx_HipHopDancing', 'mx_WaveHipHopDance',
        'mx_SnakeHipHopDance', 'mx_LockingHipHopDance', 'mx_BootyHipHopDance'
    ],
    belly: ['mx_BellyDance'],
    macarena: ['mx_MacarenaDance'],
    shuffle: [
        'mx_SalsaDancing', 'mx_SalsaDancing1', 'mx_Happy',
        'mx_StepHipHopDance', 'mx_HipHopDancing',
        'mx_BellyDance', 'mx_Happy', 'mx_MacarenaDance'
    ]
};
var FADE = 0.8;
var BLOCKED_GESTURES = {
    mx_StandUp: true, mx_Stand: true, mx_StandingUp: true, mx_Standing: true,
    mx_LeftTurn: true, mx_RightTurn: true, mx_WalkingTurn180: true
};
var LOOPING = {
    v2_BreathingIdle: true, Idle: true, WeightShift: true, v2_HappyIdle: true,
    Listening: true, Talking: true, Agreeing: true, mx_FemaleWalk: true
};
function isLooping(name) {
    return !!(name && (LOOPING[name] || name.indexOf('Danc') >= 0));
}
// Gravity-true intentional playback rates (deliberate, never underwater slow-motion).
var RATE = {
    Talking: 0.80, v2_BreathingIdle: 0.60, WeightShift: 0.58, Idle: 0.64,
    v2_HappyIdle: 0.78, Listening: 0.85,
    mx_Waving: 0.88, mx_Waving1: 0.90, mx_StandingGreeting: 0.88,
    mx_QuickFormalBow: 0.84, mx_Salute: 0.88, mx_Clapping: 0.92, mx_Thankful: 0.86,
    mx_ButtonPushing: 0.86, mx_ReachingOut: 0.86, mx_Pointing: 0.88, mx_PointingForward: 0.88,
    mx_MagicSpellCasting: 0.88, mx_WideArmSpellCasting: 0.88,
    mx_NeckStretching: 0.82, mx_ArmStretching: 0.82, mx_LookAround: 0.82, mx_Happy: 0.84,
    mx_Thinking: 0.86, mx_ThoughtfulHeadShake: 0.86, mx_ShakingHeadNo: 0.88, mx_Shrugging: 0.88,
    mx_FemaleWalk: 0.92, mx_LeftTurn: 0.90, mx_RightTurn: 0.90, mx_WalkingTurn180: 0.90,
    mx_SalsaDancing: 0.90, mx_SalsaDancing1: 0.90, mx_SalsaDancing2: 0.90,
    mx_SalsaDancing3: 0.90, mx_SalsaDancing4: 0.90,
    mx_HipHopDancing: 0.90, mx_StepHipHopDance: 0.90, mx_WaveHipHopDance: 0.88,
    mx_SnakeHipHopDance: 0.88, mx_LockingHipHopDance: 0.90, mx_BootyHipHopDance: 0.90,
    mx_BellyDance: 0.88, mx_MacarenaDance: 0.90
};

function smootherstep(t) {
    t = Math.max(0, Math.min(1, t));
    return t * t * t * (t * (6 * t - 15) + 10);
}

function create(durations, seed) {
    var s = (seed === undefined ? 1234567 : seed) >>> 0;
    function rnd() { s = (s * 1103515245 + 12345) >>> 0; return s / 4294967296; }
    var hasMxIdle = Object.keys(durations).some(function (k) { return k.indexOf('mx_') === 0 && durations[k] > 0; });
    var M = {
        mode: 'idle', cur: null, prev: null, fadeLeft: 0, fadeLen: 0,
        wantSwitch: false, force: '', oneshot: '', danceForce: '',
        danceSuite: null, danceIdx: -1, queue: [], savedMode: 'idle',
        idleStillT: 0, idleNextAccent: 45 + rnd() * 30,
        exitDanceFade: false, transId: 0
    };
    function effectiveFade(name) {
        var d = durations[name] || 1.5;
        if (M.exitDanceFade) return Math.min(1.25, d * 0.35);
        if (M.mode === 'walking') return Math.min(0.32, d * 0.25);
        if (M.oneshot) return Math.min(0.48, d * 0.25);
        if (M.mode === 'dancing') return Math.min(1.15, d * 0.28);
        if (M.mode === 'idle' && hasMxIdle) return Math.min(1.25, d * 0.30);
        return Math.min(FADE, d * 0.35);
    }
    function pool(mode) { return (POOLS[mode] || POOLS.idle).filter(function (n) { return durations[n] > 0; }); }
    function filterValid(list) { return list.filter(function (n) { return durations[n] > 0; }); }
    function pick() {
        if (M.force && durations[M.force]) return M.force;
        if (M.queue.length > 0) {
            var qn = M.queue.shift();
            if (durations[qn] > 0) return qn;
        }
        if (M.mode === 'dancing') {
            if (M.danceForce && durations[M.danceForce]) return M.danceForce;
            if (M.danceSuite && M.danceSuite.length > 0) {
                M.danceIdx = (M.danceIdx + 1) % M.danceSuite.length;
                return M.danceSuite[M.danceIdx];
            }
        }
        if (M.mode === 'idle' && hasMxIdle) {
            if (M.idleStillT < M.idleNextAccent && durations['v2_BreathingIdle'] > 0) {
                return 'v2_BreathingIdle';
            }
            var avail = IDLE_CHAINS.map(filterValid).filter(function (c) { return c.length > 0; });
            if (avail.length > 0 && M.idleStillT >= M.idleNextAccent) {
                var chain = avail[Math.floor(rnd() * avail.length)];
                M.idleStillT = 0;
                M.idleNextAccent = 45 + rnd() * 30;
                for (var ci = 1; ci < chain.length; ci++) M.queue.push(chain[ci]);
                return chain[0];
            }
        }
        var p = pool(M.mode); if (!p.length) p = pool('idle');
        if (!p.length) return '';
        var n = p[Math.floor(rnd() * p.length)];
        if (M.cur && n === M.cur.name && p.length > 1) {
            var j = p.indexOf(n);
            for (var k = 1; k < p.length && p[(j + k) % p.length] === n; k++);
            n = p[(j + k) % p.length];
        }
        return n;
    }
    function play(name, fade) {
        if (!name || !(durations[name] > 0)) return;
        M.exitDanceFade = false;
        if (M.cur && fade > 0 && !isLooping(M.cur.name)) {
            fade = Math.min(fade, Math.max(0.18, M.cur.left));
        }
        if (M.cur && fade > 0) { M.prev = M.cur; M.fadeLen = fade; M.fadeLeft = fade; } else { M.prev = null; M.fadeLeft = 0; }
        M.cur = { name: name, t: 0, left: durations[name] };
        M.transId++;
    }
    function advance(st) {
        M.cur.t = Math.min(M.cur.t + st, durations[M.cur.name]); M.cur.left -= st;
        if (M.mode === 'idle' && !M.oneshot && (M.cur.name === 'v2_BreathingIdle' || M.cur.name === 'Idle')) {
            M.idleStillT += st;
        }
        if (M.prev) {
            var pd = durations[M.prev.name];
            if (isLooping(M.prev.name) && pd > 0) {
                M.prev.t = (M.prev.t + st) % pd;
            } else {
                M.prev.t = Math.min(M.prev.t + st, pd);
            }
            M.fadeLeft -= st; if (M.fadeLeft <= 1e-9) { M.prev = null; M.fadeLeft = 0; }
        }
    }
    function step(dt) {
        if (!isFinite(dt) || dt < 0) dt = 0;
        if (!M.cur) {
            var first = (M.mode === 'idle' && durations['v2_BreathingIdle'] > 0) ? 'v2_BreathingIdle' : pick();
            play(first, 0);
        }
        if (!M.cur) return null;
        if (M.wantSwitch && !M.prev) {
            if (!M.oneshot && pool(M.mode).indexOf(M.cur.name) < 0) {
                var sw = pick();
                play(sw, effectiveFade(sw));
            }
            if (!M.oneshot) M.wantSwitch = false;
        }
        var rem = dt, guard = 0;
        while (rem > 1e-9 && guard++ < 8) {
            var curFade = effectiveFade(M.cur.name);
            if (M.cur.left <= curFade + 1e-6 && !M.prev) {
                if (M.oneshot) M.oneshot = '';
                var nxt = pick();
                play(nxt, effectiveFade(nxt));
                curFade = effectiveFade(M.cur.name);
            }
            var lim = M.prev ? M.fadeLeft : Math.max(1e-6, M.cur.left - curFade);
            var st = Math.min(rem, Math.max(1e-6, lim));
            advance(st); rem -= st;
            if (M.wantSwitch && !M.prev && !M.oneshot && pool(M.mode).indexOf(M.cur.name) < 0) {
                var sw2 = pick();
                play(sw2, effectiveFade(sw2));
                M.wantSwitch = false;
            }
        }
        return blend();
    }
    function blend() {
        var raw = M.prev ? 1 - M.fadeLeft / M.fadeLen : 1;
        var w = M.prev ? smootherstep(raw) : 1;
        return {
            cur: { name: M.cur.name, t: M.cur.t },
            prev: M.prev ? { name: M.prev.name, t: M.prev.t } : null,
            w: w,
            transitionId: M.transId
        };
    }
    return {
        setState: function (m) {
            var nm = ALIAS[m] || m;
            if (nm === 'walking') {
                M.oneshot = '';
                M.danceForce = '';
                M.danceSuite = null;
                M.queue = [];
                if (nm !== M.mode) M.queue = [];
                M.mode = nm;
                if (M.cur && M.cur.name !== 'mx_FemaleWalk' && durations['mx_FemaleWalk'] > 0) {
                    play('mx_FemaleWalk', Math.min(0.26, durations['mx_FemaleWalk'] * 0.25));
                    M.wantSwitch = false;
                } else {
                    M.wantSwitch = true;
                }
                return;
            } else if (M.mode === 'dancing') {
                M.savedMode = nm;
                return;
            }
            if (nm !== M.mode) M.queue = [];
            M.mode = nm;
            M.wantSwitch = true;
        },
        play: function (name) { M.force = name || ''; if (name && durations[name]) play(name, M.cur ? 0.3 : 0); },
        triggerGesture: function (name) {
            if (!name || BLOCKED_GESTURES[name] || !(durations[name] > 0)) return false;
            M.oneshot = name;
            M.wantSwitch = false;
            M.queue = [];
            play(name, M.cur ? Math.min(0.48, durations[name] * 0.25) : 0);
            return true;
        },
        playChain: function (names) {
            var list = filterValid(names || []);
            if (!list.length) return false;
            M.queue = list.slice(1);
            M.oneshot = '';
            M.wantSwitch = false;
            play(list[0], M.cur ? Math.min(0.45, durations[list[0]] * 0.25) : 0);
            return true;
        },
        setDance: function (on, style) {
            if (on) {
                if (M.mode !== 'dancing' && M.mode !== 'walking') M.savedMode = M.mode;
                M.mode = 'dancing';
                M.oneshot = '';
                M.wantSwitch = false;
                M.queue = [];
                var key = (style === undefined || style === null || style === '') ? 'shuffle' : String(style);
                if (DANCE_SUITES[key]) {
                    M.danceForce = '';
                    M.danceSuite = filterValid(DANCE_SUITES[key]);
                    M.danceIdx = -1;
                } else {
                    M.danceSuite = null;
                    M.danceIdx = -1;
                    M.danceForce = durations[key] > 0 ? key : '';
                }
                var dclip = pick();
                play(dclip, M.cur ? effectiveFade(dclip) : 0);
            } else {
                M.danceForce = '';
                M.danceSuite = null;
                M.danceIdx = -1;
                M.queue = [];
                if (M.mode === 'dancing') {
                    M.mode = M.savedMode || 'idle';
                    M.wantSwitch = true;
                    M.exitDanceFade = true;
                }
            }
            return M.mode === 'dancing';
        },
        step: step,
        state: function () {
            return {
                mode: M.mode,
                clip: M.cur ? M.cur.name : '',
                fading: !!M.prev,
                oneshot: M.oneshot || '',
                dancing: M.mode === 'dancing',
                queueLen: M.queue.length
            };
        }
    };
}
