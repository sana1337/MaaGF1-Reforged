"""Verified navigation and overlay controls for Gray Zone."""
PREVIEW_TITLE=('^(战斗|火力小队)点位$',(240,90,330,110))
PREVIEW_HINT=('点击空白处关闭',(500,590,300,90))
BLANK=(1100,150)


def preview_visible(b,image):
    return b.ocr(*PREVIEW_TITLE,image) and b.ocr(*PREVIEW_HINT,image)


def close_preview(following):
    return {'recognition':'And','all_of':[
            {'recognition':'OCR','expected':pattern,'roi':list(roi)}
            for pattern,roi in (PREVIEW_TITLE,PREVIEW_HINT)],
            'action':'LongPress','target':[*BLANK,1,1],'duration':150,
            'post_delay':700,'next':list(following)}


SAFE_GRAY_ENTRY={
    'recognition':'Or',
    'any_of':[
        {'recognition':'And','box_index':1,'all_of':[
            {'recognition':'OCR','expected':'据点','roi':[830,80,405,195]},
            {'recognition':'OCR','expected':'^灰域探查$','roi':[1080,490,200,145]},
        ]},
        {'recognition':'And','box_index':1,'all_of':[
            {'recognition':'OCR','expected':'战斗','roi':[300,0,260,145]},
            {'recognition':'OCR','expected':'^灰域探查$','roi':[0,430,215,180]},
        ]},
    ],
    'action':'LongPress','target':True,'target_offset':[0,0,0,0],
    'duration':150,'post_delay':1200,
    'next':['灰域_入口奖励','灰域_战斗页探查识图','灰域_灰域检测','灰域_进入灰域'],
}

# The previous sortie can finish while the client is closed. Its reward
# overlay may be the first screen after entering Gray Zone.
ENTRY_REWARD={
    'recognition':'And','all_of':[
        {'recognition':'OCR','expected':'^领取奖励$','roi':[33,182,310,103]},
        {'recognition':'OCR','expected':'^REWARD$','roi':[1070,190,168,98]},
    ],
    'action':'LongPress','target':[970,410,1,1],'duration':150,
    'post_delay':900,'max_hit':3,'timeout':30000,
    'next':['灰域_入口奖励','灰域_灰域检测','灰域_战斗页探查识图','灰域_进入灰域'],
}
