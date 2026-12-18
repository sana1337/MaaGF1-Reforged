"""Shared recognizers for verified combat interruptions."""
DISCONNECT='134保护_服务器断开'
EMPTY_HQ='134保护_总部未部署'
PICKER='134保护_二队未选中'
MESSAGE=(340,292,600,130)
BUTTON=(540,460,200,112)
START=(944,571,335,148)
DIALOGS={
    PICKER:(('选择梯队',(130,38,310,110)),('选择重装部队',(395,35,405,112)),
            ('取消',(880,588,193,113)),('^确定$',(1071,592,192,88))),
    DISCONNECT:((r'^已断开与服务器的[链连]接[。.!！]?$',MESSAGE),('关闭',BUTTON)),
    EMPTY_HQ:((r'^我方总部必须部署小队[！!。]?$',MESSAGE),('关闭',BUTTON),('开始作战',START)),
}

def stop_nodes():
    # Leave the modal untouched until the native task has fully drained.
    return {name:{'recognition':'And','all_of':[
        {'recognition':'OCR','expected':[pattern],'roi':list(roi),'threshold':.65}
        for pattern,roi in checks],'action':'StopTask','next':[]}
        for name,checks in DIALOGS.items()}

def identify(b,image,allow_picker=False):
    for name,checks in DIALOGS.items():
        if name==PICKER and not allow_picker:continue
        if all(b.ocr(pattern,roi,image) for pattern,roi in checks):
            return name
    return None
