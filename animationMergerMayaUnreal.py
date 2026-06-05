import maya.cmds as cmds
import maya.mel as mel
import os
import glob


GAP = 0
START_FRAME = None
TMP_NS = "MERGE_TMP"

_LAST_SUMMARY = []
_FOLDER_FIELD = None  # textField name, set in show_ui


def get_anim_curves_in_ns(ns):
    types = ["animCurveTA", "animCurveTL", "animCurveTU", "animCurveTT"]
    return cmds.ls(ns + ":*", type=types) or []


def get_time_range(curves):
    t_min, t_max = None, None
    for c in curves:
        if (cmds.keyframe(c, q=True, keyframeCount=True) or 0) == 0:
            continue
        f = cmds.findKeyframe(c, which="first")
        l = cmds.findKeyframe(c, which="last")
        if t_min is None or f < t_min:
            t_min = f
        if t_max is None or l > t_max:
            t_max = l
    return t_min, t_max


def find_target_attr(src_node_attr, tmp_ns):
    if "." not in src_node_attr:
        return None
    node, attr = src_node_attr.rsplit(".", 1)

    if node.startswith(tmp_ns + ":"):
        cand = node[len(tmp_ns) + 1:] + "." + attr
        if cmds.objExists(cand):
            return cand

    bare = node.split(":")[-1]
    cand = bare + "." + attr
    if cmds.objExists(cand):
        return cand

    matches = (cmds.ls(bare) or []) + (cmds.ls("*:" + bare) or [])
    matches = [m for m in matches if not m.startswith(tmp_ns + ":") and m != node]
    if matches:
        return matches[0] + "." + attr

    return None


def extract_keys(curve):
    times = cmds.keyframe(curve, q=True, timeChange=True) or []
    values = cmds.keyframe(curve, q=True, valueChange=True) or []
    in_ang = cmds.keyTangent(curve, q=True, inAngle=True) or [0.0] * len(times)
    out_ang = cmds.keyTangent(curve, q=True, outAngle=True) or [0.0] * len(times)
    in_wt = cmds.keyTangent(curve, q=True, inWeight=True) or [1.0] * len(times)
    out_wt = cmds.keyTangent(curve, q=True, outWeight=True) or [1.0] * len(times)
    itt = cmds.keyTangent(curve, q=True, itt=True) or ["auto"] * len(times)
    ott = cmds.keyTangent(curve, q=True, ott=True) or ["auto"] * len(times)

    out = []
    for i in range(len(times)):
        out.append({
            "t": times[i],
            "v": values[i],
            "ia": in_ang[i] if i < len(in_ang) else 0.0,
            "oa": out_ang[i] if i < len(out_ang) else 0.0,
            "iw": in_wt[i] if i < len(in_wt) else 1.0,
            "ow": out_wt[i] if i < len(out_wt) else 1.0,
            "itt": itt[i] if i < len(itt) else "auto",
            "ott": ott[i] if i < len(ott) else "auto",
        })
    return out


def apply_keys(target_plug, keys, time_offset):
    if not keys:
        return False
    try:
        for k in keys:
            t = k["t"] + time_offset
            cmds.setKeyframe(target_plug, time=t, value=k["v"])
        for k in keys:
            t = k["t"] + time_offset
            try:
                cmds.keyTangent(target_plug, time=(t, t), edit=True,
                                itt=k["itt"], ott=k["ott"])
            except Exception:
                pass
            try:
                cmds.keyTangent(target_plug, time=(t, t), edit=True,
                                inAngle=k["ia"], outAngle=k["oa"],
                                inWeight=k["iw"], outWeight=k["ow"])
            except Exception:
                pass
        return True
    except Exception as e:
        print("    apply fail {}: {}".format(target_plug, e))
        return False


def merge_one_file(path, ns, dst_start):
    cmds.file(path, reference=True, namespace=ns, ignoreVersion=True,
              mergeNamespacesOnClash=False, returnNewNodes=False)

    ref_node = cmds.referenceQuery(path, referenceNode=True)
    curves = get_anim_curves_in_ns(ns)

    if not curves:
        try:
            cmds.file(referenceNode=ref_node, removeReference=True)
        except Exception:
            pass
        return None, None, 0, 0

    src_min, src_max = get_time_range(curves)
    if src_min is None:
        try:
            cmds.file(referenceNode=ref_node, removeReference=True)
        except Exception:
            pass
        return None, None, 0, 0

    time_offset = dst_start - src_min

    moved = 0
    skipped = 0

    transfers = []
    for curve in curves:
        conns = cmds.listConnections(curve, source=False, destination=True, plugs=True) or []
        for src_plug in conns:
            if ".message" in src_plug or ".curveColor" in src_plug or ".isHistoricallyInteresting" in src_plug:
                continue
            target = find_target_attr(src_plug, ns)
            if not target:
                skipped += 1
                continue
            keys = extract_keys(curve)
            if not keys:
                skipped += 1
                continue
            transfers.append((target, keys))

    try:
        cmds.file(referenceNode=ref_node, removeReference=True)
    except Exception as e:
        print("  warn: could not remove reference: {}".format(e))

    for target, keys in transfers:
        if apply_keys(target, keys, time_offset):
            moved += 1
        else:
            skipped += 1

    return src_min, src_max, moved, skipped


def merge_folder(folder):
    files = []
    for ext in ("*.ma", "*.mb"):
        files.extend(glob.glob(os.path.join(folder, ext)))
    files.sort()

    if not files:
        cmds.warning("No .ma/.mb in: " + folder)
        return []

    print("\n" + "=" * 78)
    print("MERGE FROM: " + folder)
    print("Files: {}".format(len(files)))
    print("=" * 78)

    offset = START_FRAME if START_FRAME is not None else cmds.playbackOptions(q=True, min=True)
    summary = []

    for i, path in enumerate(files):
        fname = os.path.basename(path)
        name = os.path.splitext(fname)[0]
        ns = "{}{}".format(TMP_NS, i)

        print("\n[{}/{}] {}".format(i + 1, len(files), fname))

        try:
            src_min, src_max, moved, skipped = merge_one_file(path, ns, offset)
            if src_min is None:
                print("  no anim -> skip")
                continue

            duration = src_max - src_min
            dst_end = offset + duration
            print("  src {:.2f}-{:.2f}  ->  dst {:.2f}-{:.2f}   moved {}, skipped {}".format(
                src_min, src_max, offset, dst_end, moved, skipped))

            summary.append({
                "name": name,
                "start": offset,
                "end": dst_end,
                "duration": duration,
            })
            offset = dst_end + GAP

        except Exception as e:
            print("  ERROR: {}".format(e))
        finally:
            if cmds.namespace(exists=ns):
                try:
                    cmds.namespace(removeNamespace=ns, deleteNamespaceContent=True)
                except Exception:
                    pass

    if summary:
        cmds.playbackOptions(min=summary[0]["start"], max=summary[-1]["end"],
                             animationStartTime=summary[0]["start"],
                             animationEndTime=summary[-1]["end"])

    print("\n" + "=" * 78)
    print("DONE - ranges:")
    print("=" * 78)
    print("  {:<36s}  {:>10s}  {:>10s}  {:>10s}".format("name", "start", "end", "dur"))
    print("  " + "-" * 74)
    for s in summary:
        print("  {:<36s}  {:>10.2f}  {:>10.2f}  {:>10.2f}".format(
            s["name"][:36], s["start"], s["end"], s["duration"]))
    print("=" * 78)
    print("Total: {}".format(len(summary)))
    print("=" * 78 + "\n")

    return summary


# --- Game Exporter ---------------------------------------------------------

def push_to_game_exporter(*args, **kwargs):
    summary = kwargs.get("summary")
    if summary is None:
        summary = _LAST_SUMMARY
    if not summary:
        cmds.warning("No clips to push. Run merge first.")
        return

    # open Game Exporter (creates preset nodes if not yet)
    try:
        mel.eval('gameFbxExporter')
    except Exception as e:
        cmds.warning("Cannot open Game Exporter: " + str(e))
        return

    # animation clips preset is gameExporterPreset2 in Maya 2024+
    preset = "gameExporterPreset2"
    if not cmds.objExists(preset):
        cmds.warning("{} not found. Open Game Exporter, switch to Animation Clips tab once, then retry.".format(preset))
        return

    print("Using preset: {}".format(preset))

    # make sure anim export is on
    try:
        cmds.setAttr(preset + ".exportAnimation", True)
    except Exception:
        pass

    # wipe existing clips
    try:
        existing = cmds.getAttr(preset + ".animClips", multiIndices=True) or []
        for idx in existing:
            cmds.removeMultiInstance(preset + ".animClips[{}]".format(idx), b=True)
    except Exception as e:
        print("clear clips warn: " + str(e))

    # add empty clip rows in the UI
    for _ in summary:
        try:
            mel.eval('gameExp_AddNewAnimationClip 1;')
        except Exception as e:
            print("add clip warn: " + str(e))

    # fill values and refresh each row
    for i, s in enumerate(summary):
        base = "{}.animClips[{}]".format(preset, i)
        try:
            cmds.setAttr(base + ".animClipName", s["name"], type="string")
        except Exception as e:
            print("name warn [{}]: {}".format(i, e))
        try:
            cmds.setAttr(base + ".animClipStart", s["start"])
        except Exception as e:
            print("start warn [{}]: {}".format(i, e))
        try:
            cmds.setAttr(base + ".animClipEnd", s["end"])
        except Exception as e:
            print("end warn [{}]: {}".format(i, e))
        try:
            cmds.setAttr(base + ".exportAnimClip", True)
        except Exception as e:
            print("export flag warn [{}]: {}".format(i, e))
        try:
            mel.eval('gameExp_AdjustTimeline("{}", "StartClip", 16);'.format(i))
            mel.eval('gameExp_AdjustTimeline("{}", "EndClip", 16);'.format(i))
        except Exception as e:
            print("refresh warn [{}]: {}".format(i, e))

    print("Pushed {} clips to Game Exporter.".format(len(summary)))


# --- UI --------------------------------------------------------------------

def _get_folder_from_ui():
    if _FOLDER_FIELD and cmds.textField(_FOLDER_FIELD, exists=True):
        return cmds.textField(_FOLDER_FIELD, q=True, text=True).strip()
    return ""


def _set_folder_in_ui(path):
    if _FOLDER_FIELD and cmds.textField(_FOLDER_FIELD, exists=True):
        cmds.textField(_FOLDER_FIELD, e=True, text=path)


def browse_folder(*args):
    start = _get_folder_from_ui()
    kwargs = dict(fileMode=3, dialogStyle=2,
                  caption="Pick folder with .ma/.mb animations")
    if start and os.path.isdir(start):
        kwargs["startingDirectory"] = start
    res = cmds.fileDialog2(**kwargs)
    if res:
        _set_folder_in_ui(res[0])


def do_merge(*args):
    global _LAST_SUMMARY
    folder = _get_folder_from_ui()
    if not folder:
        # fall back to file dialog if nothing typed
        res = cmds.fileDialog2(fileMode=3, dialogStyle=2,
                               caption="Folder with .ma/.mb animations")
        if not res:
            return
        folder = res[0]
        _set_folder_in_ui(folder)

    if not os.path.isdir(folder):
        cmds.warning("Folder does not exist: " + folder)
        return

    s = merge_folder(folder)
    if s:
        _LAST_SUMMARY = s


def do_merge_and_export(*args):
    do_merge()
    if _LAST_SUMMARY:
        push_to_game_exporter(summary=_LAST_SUMMARY)


def show_ui():
    global _FOLDER_FIELD
    win = "animMergerUI"
    if cmds.window(win, exists=True):
        cmds.deleteUI(win)

    W = 360
    H = 196
    M = 10
    BROWSE_W = 36
    GAP = 4

    cmds.window(win, title="Anim Merger", widthHeight=(W, H), sizeable=False)

    form = cmds.formLayout(numberOfDivisions=100)

    btn_merge = cmds.button(label="Merge animations from folder", height=34,
                            command=do_merge)
    _FOLDER_FIELD = cmds.textField(placeholderText="Source folder path...",
                                   height=24)
    folder_btn = cmds.button(label="...", width=BROWSE_W, height=24,
                             command=browse_folder)
    btn_push = cmds.button(label="Push clips to Game Exporter", height=34,
                           command=push_to_game_exporter)
    sep = cmds.separator(height=4, style="in")
    btn_combo = cmds.button(label="Merge + Push to Game Exporter", height=40,
                            backgroundColor=(0.3, 0.5, 0.3),
                            command=do_merge_and_export)

    cmds.formLayout(
        form, edit=True,
        attachForm=[
            (btn_merge, "top", M),
            (btn_merge, "left", M),
            (btn_merge, "right", M),
            (_FOLDER_FIELD, "left", M),
            (folder_btn, "right", M),
            (btn_push, "left", M),
            (btn_push, "right", M),
            (sep, "left", M),
            (sep, "right", M),
            (btn_combo, "left", M),
            (btn_combo, "right", M),
            (btn_combo, "bottom", M),
        ],
        attachControl=[
            (_FOLDER_FIELD, "top", 8, btn_merge),
            (_FOLDER_FIELD, "right", GAP, folder_btn),
            (folder_btn, "top", 8, btn_merge),
            (btn_push, "top", 8, _FOLDER_FIELD),
            (sep, "top", 10, btn_push),
        ],
    )

    cmds.showWindow(win)


show_ui()