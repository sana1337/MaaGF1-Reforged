"""Local game login. Credentials never go through MAA actions or OCR."""
from pathlib import Path
import time

import numpy as np


class LoginError(RuntimeError):
    pass


def credentials(root):
    path = Path(root)/'登录配置'/'账号密码.txt'
    if not path.is_file():
        return None
    try:
        lines = path.read_text(encoding='utf-8-sig').splitlines()
    except (UnicodeError,OSError):
        raise LoginError('无法读取登录配置，请使用 UTF-8 编码保存') from None
    fields = {}
    for line in lines:
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key, sep, value = line.partition('=')
        key = key.strip()
        if not sep or key not in ('账号','密码','同意协议') or key in fields:
            raise LoginError('登录配置格式错误，请核对字段名及等号')
        fields[key] = value
    password = fields.get('密码','')
    if not password:
        return None
    if not password.strip() or len(password)>256 or not password.isprintable():
        raise LoginError('请检查登录配置中的密码，不要使用控制字符')
    return password, fields.get('同意协议','是').strip()=='是'


def _red(region):
    blue,green,red = np.moveaxis(region[:,:,:3],-1,0)
    return (red>155)&(green<108)&(blue<110)


def layout(image):
    # MAA supplies normalized BGR frames. Check both sides of each panel
    # outside editable text so the result remains stable while typing.
    if image is None or image.shape[:2]!=(720,1280):
        return None
    if not all((image[174:535,x:x+20,:3]<100).all(axis=2).mean()>.86 for x in (290,962)):
        return None
    def white(y):
        # The centre contains editable text and turns blue on Ctrl+A.
        # Only sample the permanent white gutters beside the icons.
        return all((image[y-13:y+13,x:x+10,:3]>205).all(axis=2).mean()>.85
                   for x in (350,916))
    def button(y):
        return _red(image[y-15:y+15,365:910]).mean()>.82
    if white(260) and white(340) and button(470):
        return 'form'
    if white(294) and button(428):
        return 'recent'
    return None


def _ink(image, y):
    return (image[y-17:y+17,415:863,:3].max(axis=2)<126)


def _selected(image, y):
    # Require the blue selection to span every visible character. A few
    # pixels at the caret or a partially selected address aren't sufficient.
    crop=image[y-17:y+17,415:863,:3].astype('int16')
    blue,green,red=np.moveaxis(crop,-1,0)
    highlight=((blue-red>28)&(green-red>10)&(blue>175)).sum(axis=0)>=5
    columns=np.flatnonzero(highlight)
    if len(columns)<4 or columns[0]>12:
        return False
    ink=_ink(image,y)
    return not ink[:,:max(0,columns[0]-4)].any() and not ink[:,columns[-1]+5:].any()


def _checked(image):
    # Empty box has a dark centre and a red outline. Require visible
    # foreground *inside* the border before considering it checked.
    centre=image[397:417,352:372,:3]
    return int(((_red(centre)) | (centre.min(axis=2)>165)).sum())>=45


def _ready(b):
    b.check()
    if any((b.root/'state'/f).exists() for f in ('stop.request','pause.request')):
        raise LoginError('登录期间收到停止或暂停请求')


def _foreground(b):
    import win32gui, win32process
    _ready(b)
    if (b.abort.is_set() or win32gui.GetForegroundWindow()!=b.hwnd
            or win32process.GetWindowThreadProcessId(b.hwnd)[1]!=b.game_process.pid
            or not b.game_process.is_running()
            or b.game_process.name().casefold() not in ('girlsfrontline.exe','grilsfrontline.exe')):
        raise LoginError('游戏不在前台或窗口已改变，停止粘贴')


def _ctrl_v(b):
    # MAA LongPressKey([Ctrl,V]) releases Ctrl before pressing V.
    # Keep the modifier down across the entire V press instead.
    import win32api as keys,win32con as vk
    ctrl=vk.VK_CONTROL
    v=ord('V')
    def held(key):
        return bool(keys.GetAsyncKeyState(key)&0x8000)
    def key(keycode,flags=0):
        keys.keybd_event(keycode,keys.MapVirtualKey(keycode,0),flags,0)
    _foreground(b)
    if any(held(k) for k in (ctrl,v,vk.VK_SHIFT,vk.VK_MENU,vk.VK_LWIN,vk.VK_RWIN)):
        raise LoginError('检测到其他按键仍按住，停止粘贴')
    key(ctrl)
    try:
        time.sleep(.06)
        _foreground(b)
        if not held(ctrl):
            raise LoginError('未确认 Ctrl 已按下，已取消粘贴')
        key(v)
        try:
            time.sleep(.09)
        finally:
            key(v,vk.KEYEVENTF_KEYUP)
    finally:
        key(ctrl,vk.KEYEVENTF_KEYUP)


def _paste(b,password):
    from .login_clipboard import temporary_text,ClipboardError
    _foreground(b)
    try:
        with temporary_text(password):
            _ctrl_v(b)
            time.sleep(.35)
    except ClipboardError as exc:
        raise LoginError(str(exc)) from None
    _foreground(b)


def _form(b):
    _ready(b)
    frame=b.screen()
    for _ in range(3):
        if layout(frame)=='form':
            return frame
        time.sleep(.25)
        _ready(b)
        frame=b.screen()
    raise LoginError('登录表单已变化，停止输入')


def _mask_state(frame,password):
    # Only return a category. Never record text, field images or lengths.
    ink=_ink(frame,340)
    cols=np.flatnonzero(ink.sum(axis=0)>=2)
    if not cols.size:
        return 'empty'
    spans=np.split(cols,np.flatnonzero(np.diff(cols)>1)+1)
    dots=[span for span in spans if len(span)>=3]
    if not dots:
        return 'empty'
    if len(dots)>1:
        widths=[len(span) for span in dots]
        if max(widths)-min(widths)>3:
            return 'irregular'
    if len(dots)==len(password):return 'matched'
    return 'extra' if len(dots)>len(password) else 'short'


def _password_focus(b,frame,account_pixels):
    # A blinking vertical caret inside this field is stronger evidence of
    # focus than an empty crop. Grey placeholder text can remain visible.
    baseline=frame[322:358,405:868,:3].astype('int16')
    for _ in range(12):
        time.sleep(.12)
        current=_form(b)
        if _selected(current,260) or (_ink(current,260)!=account_pixels).sum()>30:
            raise LoginError('账号栏发生变化，已停止粘贴')
        if _selected(current,340):
            return current
        crop=current[322:358,405:868,:3].astype('int16')
        change=(np.abs(crop-baseline).max(axis=2)>45)
        cols=np.flatnonzero(change.sum(axis=0)>=11)
        if len(cols) and cols[-1]-cols[0]<=4 and change.sum()<=185:
            # Accept an empty field only. A stationary, dark mask before
            # the caret means pasting would append to a previous password.
            ink=_ink(current,340).copy()
            x=int(cols[0])-10
            ink[:,max(0,x-2):max(0,x+7)]=False
            if ink.any(axis=0).sum()>4 and x>18:
                raise LoginError('密码框已有内容，请清空后重新验证')
            return current
    raise LoginError('未观察到密码框光标，未粘贴密码')


def _fill(b, password, agree):
    frame=_form(b)
    if _ink(frame,260).sum()<50:
        raise LoginError('未检测到游戏预填的账号，请手动选择账号')
    if not _checked(frame):
        if not agree:
            raise LoginError('游戏协议尚未勾选，请自行确认后再启动')
        b.click(362,407)
        if not _checked(_form(b)):
            raise LoginError('未确认游戏协议已勾选，停止登录')
    # The user keeps one account in the game. Never click or type in its field.
    b.click(620,340)
    frame=_form(b)
    account_pixels=_ink(frame,260)
    if account_pixels.sum()<50 or _selected(frame,260):
        raise LoginError('未确认预填账号或焦点仍在账号栏，未填写密码')
    before=_password_focus(b,frame,account_pixels)
    if not _checked(before):
        raise LoginError('协议勾选状态已变化，已停止粘贴')
    _paste(b,password)
    final=_form(b)
    for _ in range(6):
        if (_selected(final,260) or (_ink(final,260)!=account_pixels).sum()>30
                or not _checked(final)):
            raise LoginError('登录页面发生变化，未提交')
        masks=_ink(final,340)
        if (not _selected(final,340) and _mask_state(final,password)=='matched'
                and (masks!=_ink(before,340)).any(axis=0).sum()>4):
            break
        time.sleep(.2)
        final=_form(b)
    else:
        raise LoginError('粘贴后密码遮挡符未核对通过，未提交登录')
    _ready(b)
    b.click(640,470)


def login(b, page):
    """The caller limits password submission to once per startup."""
    try:
        _ready(b)
        frame=b.screen()
        if layout(frame)!=page:
            raise LoginError('登录界面尚未稳定，请核对游戏窗口')
        if page=='recent':
            if not b.ocr(r'登\s*[录陆]',(518,398,244,60),frame):
                raise LoginError('未识别上次登录页的登录按钮，停止登录')
            _ready(b)
            b.click(640,428)
            return
        data=credentials(b.root)
        if not data:
            raise LoginError('游戏需要重新登录，请填写 登录配置/账号密码.txt 中的密码或手动登录')
        frame=_form(b)
        if not (b.ocr(r'登\s*录|登\s*陆',(518,440,244,61),frame)
                and b.ocr('忘记密码|立即注册',(682,500,261,62),frame)):
            raise LoginError('登录按钮或表单标识不匹配，已停止输入')
        _fill(b,*data)
    except LoginError:
        raise
    except Exception:
        raise LoginError('登录操作未完成，已停止输入，请检查游戏窗口') from None
