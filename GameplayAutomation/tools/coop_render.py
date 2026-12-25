"""Render a reviewed co-op story from the original recording, never a finished Short."""
import argparse
import json
from pathlib import Path

if __package__:
    from . import funny_intro, shorts_editor, vertical_renderer, voice_analysis
    from .content_modes import COOP
else:
    import funny_intro, shorts_editor, vertical_renderer, voice_analysis
    from content_modes import COOP


def plan(story, cold_open=False):
    if not story.get("reviewed") or not story.get("captions"):
        raise ValueError("Check scene safety, Roman Hindi, censorship and active POV first")
    if story.get("isolated"):
        if story.get("game_stream",0) in story["isolated"].values():
            raise ValueError("Gameplay is not an isolated mic")
        speech = voice_analysis.transcribe(story["source"],story["isolated"])
    else:
        # Older projects: use verified mic words and editorial timing for the
        # second speaker. Never measure excitement on the gameplay/chat mix.
        if not story.get("reviewed_dialogue"):
            raise ValueError("Need isolated tracks or verified dialogue boundaries")
        speech = [c for c in story["captions"] if c[2]!=2 and "BEEP" not in c[3]]
        if story.get("transcript"):
            speech.extend(w for line in Path(story["transcript"]).read_text("utf8").splitlines()
                          for w in json.loads(line) if w[3] >= .45)
    windows = list(story["windows"])
    if not windows or any(a[1]>b[0] for a,b in zip(windows,windows[1:])):
        raise ValueError("Story must run chronologically without repeated footage")
    if sum(bool(w[5].get("stack")) for w in windows if len(w)>5)>1:
        raise ValueError("Only one joint POV window per joke")
    if "trigger" in story and not .5<=story["trigger"]-windows[0][0]<=1.5:
        raise ValueError("Start 0.5–1.5 seconds before tension")
    if "payoff" in story and not .5<=windows[-1][1]-story["payoff"]<=1:
        raise ValueError("End within a second of the payoff")
    if cold_open:
        a,b = funny_intro.opening(story.get("cue"),story.get("punchline"),enabled=True)[0]
        windows.insert(0,[a,b,*story["cue_focus"]])
    cuts, captions = [],[]
    time = 0
    for i,(start,end,x,y,width,*options) in enumerate(windows):
        opts = options[0] if options else {}
        if (cold_open and i==0) or opts.get("stack"):
            spans = [(start,end)]
        else:
            impacts = list(story.get("impacts",[]))
            if story.get("isolated"):
                impacts.extend(shorts_editor.visual_impacts(story["source"],start,end))
            spans = shorts_editor.compress(start,end,speech,impacts)
        for a,b in spans:
            left = time
            for j,(s,e) in enumerate(shorts_editor.pace([(a,b)])):
                shot = dict(start=s,end=e,path=story["source"],x=x,y=y,
                            picture_offset=opts.get("picture_offset",0),
                            width=width*(.925 if j%2 else 1),stack=opts.get("stack",False),
                            mutes=story.get("mutes",[]))
                if opts.get("mix"):
                    shot["mix"] = opts["mix"]
                elif story.get("mix"):
                    shot["mix"] = story["mix"]
                elif story.get("isolated"):
                    shot["mix"] = [(story.get("game_stream",0),.65)]+[(idx,1) for idx in story["isolated"].values()]
                cuts.append(shot)
                time += e-s
            for lo,hi,who,msg in story["captions"]:
                if min(b,hi)-max(a,lo) < .3:
                    continue
                captions.append([left+max(0,lo-a),min(time,left+hi-a),who,msg])
    for prev,cur in zip(captions,captions[1:]):
        prev[1] = min(prev[1],cur[0])
    return cuts, [c for c in captions if c[1]-c[0]>.24]


def render(story, dest, cold_open=False, *, sounds_dir=None, transitions_dir=None, history_path=None):
    cuts, caps = plan(story, cold_open)
    if __package__:
        from . import split_layout
    else:
        import split_layout
    cuts = split_layout.expand_cuts_by_layout(cuts)
    editorial = story.get("editorial") if isinstance(story.get("editorial"), dict) else {}
    return vertical_renderer.render(
        cuts,
        dest,
        COOP,
        story["header"],
        caps,
        sfx_events=story.get("sfx_events") or editorial.get("sfx_events") or (),
        transition_events=story.get("transition_events") or editorial.get("transition_events") or (),
        editorial=editorial,
        words=caps,
        sounds_dir=sounds_dir,
        transitions_dir=transitions_dir,
        history_path=history_path,
    )


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("story",type=Path)
    p.add_argument("dest",type=Path)
    p.add_argument("--cold-open",action="store_true")
    args = p.parse_args()
    render(json.loads(args.story.read_text("utf8")),args.dest,args.cold_open)
