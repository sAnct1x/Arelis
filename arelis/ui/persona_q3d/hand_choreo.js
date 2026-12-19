.pragma library
// hand_choreo.js: procedural individual-finger and multi-style arm choreography for Quick 3D.
// Applied inside Mixer.tick() onto pose[] before the single per-frame bone write pass.

function smoothstep(t) {
    t = Math.max(0.0, Math.min(1.0, t));
    return t * t * (3.0 - 2.0 * t);
}

function smootherstep(t) {
    t = Math.max(0.0, Math.min(1.0, t));
    return t * t * t * (t * (6.0 * t - 15.0) + 10.0);
}

// Finger curl profiles in degrees relative to bone rest (positive curls toward palm via sign).
var FINGER_POSES = {
    et_point: {
        R: {
            Index1: -10, Index2: -6,  Index3: -3,
            Mid1:   76,  Mid2:   90,  Mid3:   54,
            Ring1:  82,  Ring2:   94,  Ring3:  58,
            Pinky1: 86,  Pinky2:  96,  Pinky3: 60,
            Thumb1: 38,  Thumb2:  36,  Thumb3: 24
        }
    },
    open_palm: {
        R: {
            Index1: 4,   Index2: 6,   Index3: 4,
            Mid1:   6,   Mid2:   8,   Mid3: 5,
            Ring1:  8,   Ring2:  11,  Ring3: 7,
            Pinky1: 11,  Pinky2: 14,  Pinky3: 9,
            Thumb1: -14, Thumb2: -6,  Thumb3: 2
        }
    },
    gentle_grab: {
        R: {
            Index1: 32,  Index2: 40,  Index3: 24,
            Mid1:   38,  Mid2:   46,  Mid3: 28,
            Ring1:  44,  Ring2:   52,  Ring3: 32,
            Pinky1: 48,  Pinky2:   56,  Pinky3: 36,
            Thumb1: 20,  Thumb2:   24,  Thumb3: 16
        }
    },
    cradle: {
        R: {
            Index1: 12,  Index2: 16,  Index3: 10,
            Mid1:   15,  Mid2:   20,  Mid3: 12,
            Ring1:  18,  Ring2:   24,  Ring3: 14,
            Pinky1: 22,  Pinky2:   28,  Pinky3: 16,
            Thumb1: -8,  Thumb2:   4,   Thumb3: 6
        },
        L: {
            Index1: 12,  Index2: 16,  Index3: 10,
            Mid1:   15,  Mid2:   20,  Mid3: 12,
            Ring1:  18,  Ring2:   24,  Ring3: 14,
            Pinky1: 22,  Pinky2:   28,  Pinky3: 16,
            Thumb1: -8,  Thumb2:   4,   Thumb3: 6
        }
    }
};

function hasHand(style, side) {
    var spec = FINGER_POSES[style];
    return !!(spec && spec[side]);
}

function fingerTargetDeg(style, side, part, progress) {
    var spec = FINGER_POSES[style];
    if (!spec || !spec[side]) return null;
    var base = spec[side][part];
    if (base === undefined) return null;
    var p = smoothstep(Math.max(0.0, Math.min(1.0, progress || 0.0)));
    if (style === "gentle_grab") {
        var openDeg = part.indexOf("Thumb") === 0 ? -8.0 : 6.0;
        var closeT = smoothstep((p - 0.35) / 0.65);
        return openDeg + (base - openDeg) * closeT;
    }
    if (style === "open_palm" || style === "cradle") {
        var cupFade = 0.35 + 0.65 * p;
        return base * cupFade;
    }
    var curlT = smoothstep(p / 0.68);
    return base * (part.indexOf("Index") === 0 ? (0.4 + 0.6 * curlT) : curlT);
}

// Calibrated for Ellah's A-pose figure space (+X=her left, +Y=up, +Z=forward):
// - Swinging R arm forward (+Z) uses +ry; lifting R arm up (+Y) uses -rz.
// - Swinging L arm forward (+Z) uses -ry; lifting L arm up (+Y) uses +rz.
function armOffsets(style, targetFracX, targetFracY, progress) {
    var p = smootherstep(Math.max(0.0, Math.min(1.0, progress || 0.0)));
    if (!style || style === "none" || p <= 0.001) return {};

    var fy = Math.max(0.08, Math.min(0.92, Number(targetFracY || 0.45)));
    var fx = Math.max(0.05, Math.min(0.95, Number(targetFracX || 0.32)));
    var mixArm = 0.90 * p;
    var mixHand = 0.85 * p;

    if (style === "et_point") {
        var liftZ = -28.0 + (fy - 0.35) * 65.0;
        var fwdY = 44.0 + Math.max(-10.0, Math.min(10.0, (0.45 - fx) * 22.0));
        var spPitch = (fy - 0.42) * 11.0;
        return {
            CC_Base_Spine01:    { rx: spPitch * 0.45 * p, ry: -5.0 * p, rz: 0.0, restMix: 0.0 },
            CC_Base_Spine02:    { rx: spPitch * 0.55 * p, ry: -6.0 * p, rz: 0.0, restMix: 0.0 },
            CC_Base_R_Clavicle: { rx: 0.0, ry: 8.0 * p, rz: -6.0 * p, restMix: 0.70 * p },
            CC_Base_R_Upperarm: { rx: -10.0 * p, ry: fwdY * p, rz: liftZ * p, restMix: mixArm },
            CC_Base_R_Forearm:  { rx: -14.0 * p, ry: 14.0 * p, rz: 4.0 * p, restMix: mixArm },
            CC_Base_R_Hand:     { rx: -8.0 * p, ry: 6.0 * p, rz: -6.0 * p, restMix: mixHand }
        };
    }

    if (style === "open_palm") {
        var palmLift = -10.0 + (fy - 0.45) * 55.0;
        return {
            CC_Base_Spine01:    { rx: 0.0, ry: -4.0 * p, rz: 0.0, restMix: 0.0 },
            CC_Base_Spine02:    { rx: 2.0 * p, ry: -5.0 * p, rz: 0.0, restMix: 0.0 },
            CC_Base_R_Clavicle: { rx: 0.0, ry: 7.0 * p, rz: -4.0 * p, restMix: 0.72 * p },
            CC_Base_R_Upperarm: { rx: -8.0 * p, ry: 48.0 * p, rz: palmLift * p, restMix: mixArm },
            CC_Base_R_Forearm:  { rx: -24.0 * p, ry: 22.0 * p, rz: 10.0 * p, restMix: mixArm },
            CC_Base_R_Hand:     { rx: 18.0 * p, ry: -26.0 * p, rz: -14.0 * p, restMix: mixHand }
        };
    }

    if (style === "gentle_grab") {
        var lowZ = 10.0 + Math.max(0.0, fy - 0.55) * 26.0;
        var lowLean = 4.0 + Math.max(0.0, fy - 0.55) * 14.0;
        return {
            CC_Base_Spine01:    { rx: lowLean * 0.45 * p, ry: -6.0 * p, rz: 0.0, restMix: 0.0 },
            CC_Base_Spine02:    { rx: lowLean * 0.55 * p, ry: -6.0 * p, rz: 0.0, restMix: 0.0 },
            CC_Base_R_Clavicle: { rx: 0.0, ry: 8.0 * p, rz: -2.0 * p, restMix: 0.72 * p },
            CC_Base_R_Upperarm: { rx: 4.0 * p, ry: 42.0 * p, rz: lowZ * p, restMix: mixArm },
            CC_Base_R_Forearm:  { rx: -22.0 * p, ry: 18.0 * p, rz: 4.0 * p, restMix: mixArm },
            CC_Base_R_Hand:     { rx: 8.0 * p, ry: -10.0 * p, rz: 4.0 * p, restMix: mixHand }
        };
    }

    if (style === "cradle") {
        // Two-hand cradle held clearly forward & cupped together in front of her 3/4 silhouette.
        return {
            CC_Base_Spine01:    { rx: 3.0 * p, ry: -4.0 * p, rz: 0.0, restMix: 0.0 },
            CC_Base_Spine02:    { rx: 4.0 * p, ry: -5.0 * p, rz: 0.0, restMix: 0.0 },
            CC_Base_R_Clavicle: { rx: 0.0, ry: 12.0 * p, rz: -4.0 * p, restMix: 0.85 * p },
            CC_Base_R_Upperarm: { rx: -10.0 * p, ry: 50.0 * p, rz: 16.0 * p, restMix: mixArm },
            CC_Base_R_Forearm:  { rx: -42.0 * p, ry: 20.0 * p, rz: 6.0 * p, restMix: mixArm },
            CC_Base_R_Hand:     { rx: 14.0 * p, ry: -22.0 * p, rz: -14.0 * p, restMix: mixHand },
            CC_Base_L_Clavicle: { rx: 0.0, ry: -14.0 * p, rz: 2.0 * p, restMix: 0.85 * p },
            CC_Base_L_Upperarm: { rx: -10.0 * p, ry: -58.0 * p, rz: -12.0 * p, restMix: mixArm },
            CC_Base_L_Forearm:  { rx: -42.0 * p, ry: -22.0 * p, rz: -6.0 * p, restMix: mixArm },
            CC_Base_L_Hand:     { rx: 14.0 * p, ry: 22.0 * p, rz: 14.0 * p, restMix: mixHand }
        };
    }

    return {};
}
