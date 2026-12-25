"""Timed Roman Hindi overlays. Text never extends into the bottom 30%."""
import re
from math import ceil


def chunks(text):
    words = text.split()
    if not words:
        return []
    if len(words) == 1:
        return words
    n = ceil(len(words)/4)
    return [" ".join(words[i*len(words)//n:(i+1)*len(words)//n]) for i in range(n)]


def stamp(t):
    s,cs = divmod(round(t*100),100)
    return f"{s//3600}:{s//60%60:02d}:{s%60:02d}.{cs:02d}"


def subtitles(path, headline, captions, seconds, *, solo=False):
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Hook,Arial,90,&H0046FFCE,&H00FFFFFF,&H000C1019,&H70000000,-1,0,0,0,100,100,0,0,1,6,3,5,0,0,0,1
Style: Pop,Arial,76,&H00FFFFFF,&H00FFFFFF,&H000C1019,&H80000000,-1,0,0,0,100,100,0,0,1,6,3,5,0,0,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    def line(start,end,kind,text,pos,size,color):
        text = re.sub(r"[{}\\\r\n]", "", text)
        size = min(size,int(1280/max(1,len(text))))
        fx = r"\fscx92\fscy92\t(0,75,\fscx100\fscy100)" if kind=="Pop" else ""
        return (f"Dialogue: 0,{stamp(start)},{stamp(end)},{kind},,0,0,0,,"
                f"{{\\pos({pos})\\fs{size}\\c&H{color}&{fx}}}{text}\n")
    text = header+line(0,seconds,"Hook",headline.upper(),"530,165" if solo else "540,148",98,"46FFCE")
    for start,end,speaker,msg in captions:
        if "BEEP" in msg.upper():
            continue
        parts = chunks(msg)
        for i,part in enumerate(parts):
            a,b = (start+(end-start)*j/len(parts) for j in (i,i+1))
            text += line(a,b,"Pop",part,"495,1240",80,["FFFFFF","61D6FF","F5E354"][speaker])
    path.write_text(text,encoding="utf8")
