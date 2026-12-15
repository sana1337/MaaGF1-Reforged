"""Compatibility only; retain the bundled dormitory/chess strategies."""
import json

def dormitory_overrides(root):
    result={
        '宿舍_数量排序':{'next':['宿舍_进入宿舍','宿舍_点击第一个好友','宿舍_数量排序']},
        '宿舍_点击点赞':{'expected':['点赞','ke'],'post_delay':450},
        '宿舍_点击下一个宿舍':{'roi':[1100,638,165,45],'only_rec':True,'post_delay':950},
        # Message is only the current friend's liked state, never a loop terminator.
        '宿舍_完成点赞回主菜单':{'enabled':False},
        '宿舍_偷电成功':{'next':['宿舍_点击点赞','宿舍_点击下一个宿舍','宿舍_偷电成功']},
    }
    for path in (root/'resources/pipeline/tasks/Base/Dormitory').glob('*.json'):
        for name,node in json.loads(path.read_text('utf-8-sig')).items():
            if node.get('action')=='LongPress':
                result.setdefault(name,{})['duration']=120
    return result


def chess_overrides(root):
    result={
        '兵棋兼容_返回主循环':{'recognition':'DirectHit','action':'DoNothing','next':[]},
        '兵棋兼容_技能不可用':{'recognition':'And','all_of':[
            {'recognition':'OCR','expected':'无法使用|请选择.*单位','roi':[0,530,1280,190]},
            {'recognition':'OCR','expected':'取消','roi':[985,570,150,90]}],
            'box_index':1,'action':'LongPress','duration':150,'target':True,'post_delay':500,'next':[]},
    }
    for path in (root/'resources/pipeline/tasks/Base/Cafe/Chess').glob('*.json'):
        for name,node in json.loads(path.read_text('utf-8-sig')).items():
            change={}
            if node.get('action')=='LongPress':
                change.update(duration=120,post_delay=max(250,node.get('post_delay',0)))
            if name.startswith('兵棋战斗_'):
                change['on_error']=['兵棋兼容_返回主循环']
            if change:
                result[name]=change
    result.setdefault('兵棋战斗_结束购买',{}).update(expected=r'^\d$',only_rec=True)
    result.setdefault('兵棋战斗_使用技能',{})['next']=['兵棋兼容_技能不可用','兵棋战斗_右下识别区']
    # The current reinforcements skill requires a board-unit target that the
    # original generic click strategy cannot choose. Optional skill use must
    # not block its normal move/attack/end-turn actions.
    result['兵棋战斗_使用技能']['enabled']=False
    for path in (root/'resources/pipeline/tasks/Base/Cafe/Chess').glob('*.json'):
        for name,node in json.loads(path.read_text('utf-8-sig')).items():
            if name in ('兵棋进入_战斗中','兵棋进入_开始游戏'):
                result.setdefault(name,{})['next']=['[JumpBack]兵棋兼容_技能不可用']+[
                    n for n in node['next'] if n!='[JumpBack]兵棋战斗_使用技能']+['[JumpBack]兵棋战斗_使用技能']
    return result
