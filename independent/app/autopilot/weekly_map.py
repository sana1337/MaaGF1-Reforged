"""Locate the unique 5-4E question-node constellation, independent of pan."""
import math

TARGET=(663,442)
OFFSETS=((-116,75),(-431,73),(164,-192))

def anchor(hits,tolerance=14):
    points=[(h.box[0]+h.box[2]/2,h.box[1]+h.box[3]/2) for h in hits]
    valid=[]
    for x,y in points:
        support=sum(any(math.hypot(px-x-dx,py-y-dy)<=tolerance for px,py in points)
                    for dx,dy in OFFSETS)
        if support>=2:valid.append((x,y))
    if len(valid)!=1:raise ValueError('未唯一确认5-4E三个问号节点的相对位置')
    return valid[0]
