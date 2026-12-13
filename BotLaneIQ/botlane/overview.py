"""Compact draft companion with champion cards. Local display only."""
from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import Qt, QRectF, QPointF, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QApplication,QComboBox,QFrame,QHBoxLayout,QLabel,QMenu,QPushButton,
                               QScrollArea,QSizePolicy,QVBoxLayout,QWidget)
from .ui_widgets import ASSETS, advisory_summary, label
from .overview_layout import candidate_title, profile_rows, overview_caption, result_view_key, overview_breakdown

# Reference: full-bleed illustration, cut corners, pink primary border,
# ivory serif names, cream numerals, two equal secondary cards, navy ground.
OVERVIEW_STYLE = """
QWidget#overview, QWidget#ovBody, QWidget#ovViewport {background:#0b1222; border:none;}
QWidget {color:#f4efe4;}
QLabel {background:transparent; border:none;}
QFrame#ovHeader {background:transparent; border:none;}
QLabel#ovPickTag {background:#ed8fc3;color:#171321;font-size:11px;font-weight:800;padding:5px 8px;}
QLabel#ovSmall {color:#aba5f1;font-size:11px;font-weight:600;}
QLabel#ovScore {color:#f7f2e7;font-size:42px;font-weight:800;}
QLabel#ovScoreCaption {color:#b4b8c5;font-size:10px;font-weight:600;}
QLabel#ovNote {color:#f0ede3;font-size:13px;font-weight:650;}
QLabel#ovRisk {color:#a7adbd;font-size:11px;}
QLabel#ovProfile {color:#ada4ff;font-size:11px;font-weight:600;}
QLabel#ovMetric {color:#c3c4cb;font-size:11px;}
QLabel#ovMetricValue {font-size:11px;font-weight:700;}
QLabel#ovAltRank {background:#0c1323;color:#f4efe4;font-family:Georgia;font-size:14px;font-weight:700;padding:3px 6px;}
QLabel#ovAltScore {color:#f7f2e7;font-size:23px;font-weight:800;}
QFrame#ovHeroCard {background:transparent;border:none;}
QPushButton#ovAltCard {background:transparent;border:none;padding:0;}
QPushButton#ovControl {background:#10192a;color:#f4efe4;border:1px solid #293144;border-radius:4px;padding:0;font-size:17px;font-weight:700;}
QPushButton#ovControl:hover {background:#293347;}
QPushButton#ovDetails {background:#121c30;border:1px solid #727985;border-radius:2px;color:#f4efe4;font-size:12px;font-weight:800;padding:8px;}
QPushButton#ovDetails:hover {background:#243047;border-color:#ed8fc3;}
QPushButton#ovDetails:focus {border:1px solid #ed8fc3;}
QFrame#ovDivider {background:#2a3041;border:none;max-height:1px;min-height:1px;}
QMenu {background:#111b2d;color:#f4efe4;border:1px solid #697181;padding:4px;}
QMenu::item {padding:6px 21px 6px 12px;} QMenu::item:selected {background:#303a50;}
QMenu::item:disabled {color:#8790a0;} QMenu::separator {height:1px;background:#30394a;margin:5px;}
QScrollArea#ovScroll {background:#0b1222;border:none;}
QScrollBar:vertical {width:4px;background:#0b1222;} QScrollBar::handle:vertical {background:#49536a;min-height:25px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
"""

def _lbl(text,name,wrap=False):
    result=label(text,name,wrap)
    result.setTextFormat(Qt.TextFormat.PlainText)
    if wrap:result.setMinimumWidth(0);result.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
    return result


def _text(widget,value):
    if widget.text()!=value:widget.setText(value)


def _visible(widget,visible):
    if widget.isHidden()==bool(visible):widget.setVisible(visible)


def _btn(text, tooltip, callback, name='ovControl'):
    button=QPushButton(text);button.setObjectName(name);button.setToolTip(tooltip);button.setAccessibleName(tooltip)
    button.clicked.connect(lambda checked=False:callback());return button



# Art direction for the local official splash files, based on the visible face.
# Coordinates are normalized and are not gameplay data.
FOCUS={
'Alistar':(.61,.39),'Aphelios':(.60,.23),'Ashe':(.72,.34),'Bard':(.65,.37),'Blitzcrank':(.58,.42),'Braum':(.72,.30),
'Caitlyn':(.70,.27),'Corki':(.67,.40),'Draven':(.73,.28),'Ezreal':(.62,.27),'Janna':(.80,.37),'Jhin':(.60,.25),
'Jinx':(.61,.30),'Kaisa':(.60,.28),'Kalista':(.62,.26),'Karma':(.73,.25),'Karthus':(.62,.35),'KogMaw':(.70,.53),
'Leona':(.76,.19),'Lucian':(.70,.34),'Lulu':(.68,.35),'Lux':(.60,.34),'Milio':(.56,.27),'MissFortune':(.72,.38),
'Morgana':(.74,.30),'Nami':(.77,.37),'Nautilus':(.68,.39),'Neeko':(.52,.27),'Nilah':(.66,.34),'Pantheon':(.45,.32),
'Poppy':(.60,.29),'Pyke':(.57,.30),'Rakan':(.57,.24),'Rell':(.47,.23),'Renata':(.59,.28),'Samira':(.59,.30),
'Senna':(.56,.35),'Seraphine':(.48,.25),'Sivir':(.57,.27),'Smolder':(.50,.37),'Sona':(.68,.24),'Soraka':(.65,.32),
'Swain':(.70,.26),'TahmKench':(.66,.42),'Taric':(.68,.27),'Thresh':(.62,.29),'Tristana':(.67,.31),'Twitch':(.65,.27),
'Varus':(.48,.31),'Vayne':(.66,.34),'Veigar':(.65,.30),'Velkoz':(.58,.47),'Vex':(.56,.40),'Xayah':(.39,.30),
'Yunara':(.58,.38),'Yuumi':(.55,.38),'Zeri':(.60,.38),'Ziggs':(.70,.37),'Zilean':(.56,.35),'Zyra':(.72,.36),
}

@lru_cache(maxsize=36)
def _official_pixmap(champion,splash=False):
    pix=QPixmap(str(ASSETS/'splashes'/f'{champion}.jpg')) if splash else QPixmap()
    if pix.isNull():pix=QPixmap(str(ASSETS/'portraits'/f'{champion}.png'))
    return pix

@lru_cache(maxsize=96)
def _official_icon(champion):
    return QIcon(str(ASSETS/'portraits'/f'{champion}.png')) if champion else QIcon()


def _cut_path(width,height,cut=9,inset=0.8):
    l,t,r,b=inset,inset,width-inset,height-inset
    c=max(0,min(cut,(r-l)/3,(b-t)/3));path=QPainterPath()
    path.moveTo(l+c,t);path.lineTo(r-c,t);path.lineTo(r,t+c);path.lineTo(r,b-c)
    path.lineTo(r-c,b);path.lineTo(l+c,b);path.lineTo(l,b-c);path.lineTo(l,t+c);path.closeSubpath()
    return path

class Artwork(QWidget):
    """DPR-aware cached full-card splash and fade. No paint on pure movement."""
    def __init__(self,parent=None,*,hero=True):
        super().__init__(parent);self.hero=hero;self.champions=();self.pixmaps=[];self._cache_key=None;self._composite=QPixmap()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents,True)
    def set_champions(self,champions):
        ids=tuple(champions)[:2]
        if ids==self.champions:return
        self.champions=ids;self.pixmaps=[_official_pixmap(c,True) for c in ids];self._cache_key=None
        self.setAccessibleName('Immagini ufficiali · '+' + '.join(ids));self.update()
    def _render(self):
        w,h=self.width(),self.height();dpr=self.devicePixelRatioF()
        if w<2 or h<2:return
        key=(w,h,dpr,self.champions)
        if self._cache_key==key:return
        self._cache_key=key;canvas=QPixmap(max(1,round(w*dpr)),max(1,round(h*dpr)));canvas.setDevicePixelRatio(dpr);canvas.fill(Qt.GlobalColor.transparent)
        p=QPainter(canvas);p.setRenderHint(QPainter.RenderHint.Antialiasing);p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        path=_cut_path(w,h,10 if self.hero else 9);p.setClipPath(path);p.fillRect(QRectF(0,0,w,h),QColor('#0d1526'))
        art_h=h*(.71 if self.hero else 1.0);n=max(1,len(self.pixmaps));cell=w/n
        for i,pix in enumerate(self.pixmaps):
            if pix.isNull():continue
            ratio=cell/art_h
            if pix.width()/pix.height()>1.2:
                # Zoom the original wide art around the face. In duo use a
                # narrower crop without squeezing either illustration.
                sh=min(pix.height()*((.66 if n==1 else .76) if self.hero else .72),pix.width()/ratio);sw=sh*ratio
                fx,fy=FOCUS.get(self.champions[i],(.60,.30))
                sx=max(0,min(pix.width()-sw,pix.width()*fx-sw*.50))
                sy=max(0,min(pix.height()-sh,pix.height()*fy-sh*.43))
            else:
                sw=min(pix.width(),pix.height()*ratio);sh=min(pix.height(),pix.width()/ratio);sx=(pix.width()-sw)*.5;sy=(pix.height()-sh)*.30
            p.drawPixmap(QRectF(i*cell,0,cell,art_h),pix,QRectF(sx,sy,sw,sh))
        if n>1:p.fillRect(QRectF(cell-.5,0,1,art_h),QColor(12,18,32,180))
        grad=QLinearGradient(0,0,0,art_h)
        for pos,color in ((0,QColor(13,21,38,70)),(.35,QColor(13,21,38,0)),(.63,QColor(13,21,38,95)),(1,QColor('#0d1526'))):grad.setColorAt(pos,color)
        p.fillRect(QRectF(0,0,w,art_h),QBrush(grad))
        if self.hero:
            p.setBrush(Qt.BrushStyle.NoBrush)
            for thickness,alpha in ((12,12),(7,20),(3,35)):
                p.setPen(QPen(QColor(237,143,195,alpha),thickness));p.drawPath(path)
        p.setClipping(False)
        p.setPen(QPen(QColor('#ef9bce' if self.hero else '#737a89'),1.4));p.setBrush(Qt.BrushStyle.NoBrush);p.drawPath(path)
        p.end();self._composite=canvas
    def paintEvent(self,event):
        self._render();p=QPainter(self)
        if not self._composite.isNull():p.drawPixmap(0,0,self._composite)
        p.end()

class ArtFrame(QFrame):
    def __init__(self):
        super().__init__();self.setObjectName('ovHeroCard');self.art=Artwork(self);self.art.lower()
    def resizeEvent(self,event):
        super().resizeEvent(event);self.art.setGeometry(self.rect());self.art.lower()

class FittedTitle(QLabel):
    """Fit each line inside its own box; long names never cross other cards."""
    def __init__(self,hero=True):
        super().__init__();self.hero=hero;self._lines=();self._fit_key=None
        self.setTextFormat(Qt.TextFormat.PlainText);self.setWordWrap(False)
        self.setMinimumWidth(0);self.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed)
    def set_names(self,lines):
        self._lines=tuple(str(x) for x in lines);self._fit_key=None;self.setToolTip(' + '.join(self._lines));self.setAccessibleName(self.toolTip());self._fit()
    def resizeEvent(self,event):super().resizeEvent(event);self._fit()
    def _fit(self):
        width=max(1,self.contentsRect().width());key=(width,self._lines)
        if key==self._fit_key:return
        self._fit_key=key;duo=len(self._lines)>1
        size=(23 if duo else 30) if self.hero else (13 if duo else 17)
        floor=13 if self.hero else 10
        font=QFont('Georgia');font.setBold(True);font.setPixelSize(size)
        from PySide6.QtGui import QFontMetrics
        text=[line.upper() for line in self._lines]
        while size>floor and any(QFontMetrics(font).horizontalAdvance(line)>width for line in text):
            size-=1;font.setPixelSize(size)
        fm=QFontMetrics(font);self.setFont(font);self.setFixedHeight(fm.lineSpacing()*max(1,len(text))+2)
        _text(self,'\n'.join(fm.elidedText(line,Qt.TextElideMode.ElideRight,width) for line in text))

class BriefLabel(QLabel):
    def __init__(self,name='ovNote'):
        super().__init__();self.setObjectName(name);self.setTextFormat(Qt.TextFormat.PlainText)
        self.setMinimumWidth(0);self.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed);self._full='';self._wrap_width=-1
    def set_full_text(self,text):
        self._full=' '.join(str(text or '').split());self.setToolTip(self._full);self._wrap_width=-1;self._wrap()
    def resizeEvent(self,event):super().resizeEvent(event);self._wrap()
    def showEvent(self,event):super().showEvent(event);self._wrap_width=-1;self._wrap()
    def _wrap(self):
        width=max(1,self.contentsRect().width());fm=self.fontMetrics();height=fm.lineSpacing()*2+1
        if self.minimumHeight()!=height or self.maximumHeight()!=height:self.setFixedHeight(height)
        if width==self._wrap_width:return
        self._wrap_width=width;words=self._full.split();first=[]
        while words and fm.horizontalAdvance(' '.join(first+[words[0]]))<=width:first.append(words.pop(0))
        if not first and words:first=[fm.elidedText(words.pop(0),Qt.TextElideMode.ElideRight,width)]
        lines=[' '.join(first)]
        if words:lines.append(fm.elidedText(' '.join(words),Qt.TextElideMode.ElideRight,width))
        _text(self,'\n'.join(lines))

class MetricBar(QWidget):
    def __init__(self):
        super().__init__();self.value=None;self.setFixedHeight(5);self.setMinimumWidth(20);self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
    def set_value(self,value):
        if value!=self.value:self.value=value;self.update()
    def paintEvent(self,event):
        p=QPainter(self);p.fillRect(self.rect(),QColor('#273043'))
        if self.value is not None and self.value:
            # Same fixed visual scale for all contributions; signed numeric
            # value remains exact, width saturates at 8 index points.
            width=min(self.width(),max(1,round(self.width()*abs(self.value)/8)))
            p.fillRect(0,0,width,self.height(),QColor('#56ca9a' if self.value>0 else '#e77b89'))
        p.end()

class DragHeader(QFrame):
    """Prefer the operating system's native drag. Only move our own panel."""
    dragged=Signal();redock=Signal()
    def __init__(self,parent=None):
        super().__init__(parent);self._offset=None;self._press=None;self._moving=False;self.setObjectName('ovHeader');self.setCursor(Qt.CursorShape.SizeAllCursor)
    def mousePressEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton:
            self._press=event.globalPosition().toPoint();self._offset=self._press-self.window().frameGeometry().topLeft();self._moving=False;event.accept()
        else:super().mousePressEvent(event)
    def mouseMoveEvent(self,event):
        if self._offset is None or not event.buttons() & Qt.MouseButton.LeftButton:return
        current=event.globalPosition().toPoint()
        if not self._moving:
            if (current-self._press).manhattanLength()<QApplication.startDragDistance():return
            self._moving=True;self.dragged.emit()
            handle=self.window().windowHandle()
            if handle is not None and handle.startSystemMove():
                self._offset=None;self._press=None;event.accept();return
        point=current-self._offset
        screen=QApplication.screenAt(current) or self.window().screen()
        if screen:
            r=screen.availableGeometry();win=self.window()
            point.setX(max(r.left(),min(point.x(),r.right()-win.width()+1)))
            point.setY(max(r.top(),min(point.y(),r.bottom()-win.height()+1)))
        self.window().move(point);event.accept()
    def mouseReleaseEvent(self,event):
        self._offset=None;self._press=None;self._moving=False;super().mouseReleaseEvent(event)
    def mouseDoubleClickEvent(self,event):
        self._offset=None;self._press=None;self._moving=False;self.redock.emit();event.accept()



class AlternativeRow(QPushButton):
    """Vertical alternative tile with independent text bounds and full art."""
    def __init__(self,index,callback,parent=None):
        super().__init__(parent);self.index=index;self.setObjectName('ovAltCard');self.setFixedHeight(126)
        self.setMinimumWidth(0);self.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed)
        self.art=Artwork(self,hero=False);self.art.lower();self.clicked.connect(lambda checked=False:callback(self.index))
        layout=QVBoxLayout(self);layout.setContentsMargins(11,10,9,10);layout.setSpacing(0)
        rank=_lbl('II' if index==1 else 'III','ovAltRank');layout.addWidget(rank,0,Qt.AlignmentFlag.AlignLeft);layout.addStretch(1)
        self.title=FittedTitle(False);layout.addWidget(self.title)
        self.score=_lbl('','ovAltScore');layout.addWidget(self.score)
        for child in (rank,self.title,self.score):child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents,True)
    def resizeEvent(self,event):
        super().resizeEvent(event);self.art.setGeometry(self.rect());self.art.lower()
    def set_candidate(self,item,names,mode):
        ids,name=candidate_title(item,names,mode);self.art.set_champions(ids);self.title.set_names([names.get(c,c) for c in ids]);_text(self.score,f"{item['score']:.1f}")
        self.setAccessibleName('Analisi di '+name);self.setToolTip('Analisi di '+name)

class MatchupsButton(QPushButton):
    """The reference's outlined, clipped-corner footer."""
    def __init__(self):
        super().__init__('MATCHUPS  ›');self.setObjectName('ovDetails');self.setFixedHeight(38)
        font=QFont('Segoe UI');font.setBold(True);font.setPixelSize(12);self.setFont(font)
    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing);path=_cut_path(self.width(),self.height(),6)
        p.setPen(QPen(QColor('#ed8fc3' if self.hasFocus() or self.underMouse() else '#727985'),1.1))
        p.setBrush(QColor('#253148' if self.underMouse() else '#121c30'));p.drawPath(path)
        p.setPen(QColor('#f4efe4' if self.isEnabled() else '#aab0bf'));p.setFont(self.font());p.drawText(self.rect(),Qt.AlignmentFlag.AlignCenter,self.text());p.end()

class OverviewWindow(QWidget):
    """Only a live view; no ranking, client writes or independent acquisition."""
    dismissed=Signal();redock_requested=Signal();open_main=Signal();detail_requested=Signal(int,object);all_requested=Signal();role_changed=Signal(str,object);mode_changed=Signal(str)
    def __init__(self,*,preview=False):
        flags=Qt.WindowType.Tool|Qt.WindowType.FramelessWindowHint|Qt.WindowType.WindowStaysOnTopHint
        super().__init__(None,flags);self.preview=preview;self.setFont(QFont('Segoe UI',9));self.setObjectName('overview');self.setWindowTitle('BotLane IQ · '+('Anteprima' if preview else 'Panoramica'));self.setStyleSheet(OVERVIEW_STYLE)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating,True);self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose,False);self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        self.setWindowIcon(QIcon(str(ASSETS/'brand'/'app.ico')));self.setMinimumSize(210,240);self.resize(286,676);self.detached=preview
        self._rows=None;self._mode=None;self._empty=None;self._view_key=None;self._roles_key=None;self._names={};self._menu=None
        layout=QVBoxLayout(self);layout.setContentsMargins(0,0,0,0);layout.setSpacing(0)
        self.scroll=QScrollArea();self.scroll.setObjectName('ovScroll');self.scroll.viewport().setObjectName('ovViewport');self.scroll.setWidgetResizable(True);self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body=QWidget();body.setObjectName('ovBody');body.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True);self.content=QVBoxLayout(body);self.content.setContentsMargins(10,9,10,9);self.content.setSpacing(8);self.content.setAlignment(Qt.AlignmentFlag.AlignTop);self.scroll.setWidget(body);layout.addWidget(self.scroll)
        # Invisible controls mirror the live parent fields; the card's menu is
        # the only visible place to change mode or correct opponent roles.
        self.draft_caption=_lbl('Anteprima · dati demo' if preview else 'Draft','ovSmall');self.draft_caption.setParent(self);self.draft_caption.hide()
        self.mode=QComboBox(self);self.mode.setAccessibleName('Tipo di consiglio')
        for text,value in [('Coppia','duo'),('ADC','adc'),('Support','support')]:self.mode.addItem(text,value)
        self.mode.currentIndexChanged.connect(lambda _:self.mode_changed.emit(self.mode.currentData()));self.mode.setEnabled(not preview);self.mode.hide()
        self.enemy_controls=QWidget(self);self.enemy_controls.hide();self.role_boxes={};self.role_labels={}
        for role,title in [('adc','ADC avv.'),('support','SUP avv.')]:
            cap=_lbl(title,'ovSmall');cap.setParent(self.enemy_controls);self.role_labels[role]=cap
            combo=QComboBox(self.enemy_controls);combo.addItem('—',None);combo.currentIndexChanged.connect(lambda _,r=role:self.role_changed.emit(r,self.role_boxes[r].currentData()));self.role_boxes[role]=combo
        self.ally_text=_lbl('','ovSmall',True);self.ally_text.setParent(self);self.ally_text.hide()
        self.empty_card=ArtFrame();self.empty_card.setFixedHeight(146);e=QVBoxLayout(self.empty_card);e.setContentsMargins(12,10,12,16);e.addWidget(self._header('BOTLANE IQ'));e.addStretch(1)
        self.empty_label=_lbl('In attesa dei pick','ovNote',True);self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter);e.addWidget(self.empty_label);e.addStretch(1);self.content.addWidget(self.empty_card)
        self.hero_card=ArtFrame();self.hero_card.setFixedHeight(460);self.hero_art=self.hero_card.art
        box=QVBoxLayout(self.hero_card);box.setContentsMargins(18,11,18,14);box.setSpacing(3)
        self.header=self._header('I   YOUR PICK' + (' · DEMO' if preview else ''));box.addWidget(self.header);box.addStretch(1)
        self.hero_name=FittedTitle(True);box.addWidget(self.hero_name)
        identity=QHBoxLayout();identity.setSpacing(5);self.hero_score=_lbl('','ovScore');self.hero_score.setToolTip('Indice del motore 0–100; non è una probabilità di vittoria.');identity.addWidget(self.hero_score)
        self.score_caption=_lbl('/100','ovScoreCaption');self.score_caption.setMinimumWidth(0);identity.addWidget(self.score_caption,0,Qt.AlignmentFlag.AlignBottom);identity.addStretch(1);box.addLayout(identity)
        self.strength=BriefLabel();box.addWidget(self.strength)
        # Keep the detailed risk accessible in the main analysis, not a second
        # block of text on the reference-style card.
        self.risk=BriefLabel('ovRisk');self.risk.setParent(self);self.risk.hide()
        self.profiles_widget=QWidget();pl=QVBoxLayout(self.profiles_widget);pl.setContentsMargins(0,0,0,0);pl.setSpacing(0);self.profile_fields={}
        for role,title in [('adc','ADC'),('support','SUP')]:
            widget=QWidget();row=QHBoxLayout(widget);row.setContentsMargins(0,0,0,0);row.setSpacing(3)
            role_label=_lbl(title,'ovProfile');row.addWidget(role_label);result=_lbl('','ovProfile');row.addWidget(result,1);recent=_lbl('','ovProfile');recent.setAlignment(Qt.AlignmentFlag.AlignRight);row.addWidget(recent);pl.addWidget(widget);self.profile_fields[role]=(widget,role_label,result,recent)
        box.addWidget(self.profiles_widget);box.addSpacing(5);divider=QFrame();divider.setObjectName('ovDivider');box.addWidget(divider);box.addSpacing(3)
        self.metrics=[]
        for label_text in ('Matchup','Rendimento','Rischi','Sinergia'):
            line=QHBoxLayout();line.setContentsMargins(0,0,0,0);line.setSpacing(7);name=_lbl(label_text,'ovMetric');name.setFixedWidth(78);line.addWidget(name)
            bar=MetricBar();line.addWidget(bar,1);value=_lbl('—','ovMetricValue');value.setFixedWidth(36);value.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter);line.addWidget(value);box.addLayout(line);self.metrics.append((name,bar,value))
        self.content.addWidget(self.hero_card);self.hero_card.hide()
        self.alternatives=[AlternativeRow(i,self._detail) for i in (1,2)];self.alternative_panel=QWidget();alt=QHBoxLayout(self.alternative_panel);alt.setContentsMargins(0,0,0,0);alt.setSpacing(8)
        for row in self.alternatives:alt.addWidget(row,1);row.hide()
        self.content.addWidget(self.alternative_panel);self.alternative_panel.hide()
        self.footer=QWidget();footer=QHBoxLayout(self.footer);footer.setContentsMargins(0,0,0,0)
        self.details=MatchupsButton();self.details.setToolTip('Apri il confronto completo dei matchup');self.details.setAccessibleName('Matchups · confronto completo');self.details.clicked.connect(lambda checked=False:self._matchups());footer.addWidget(self.details,1);self.content.addWidget(self.footer);self.footer.hide()
        if preview:self.details.setEnabled(False)
        # Both cards stay visible and interactive (preview just suppresses live signals).
    def _header(self,title):
        header=DragHeader();header.dragged.connect(self._detach);header.redock.connect(self._redock)
        bar=QHBoxLayout(header);bar.setContentsMargins(0,0,0,0);bar.setSpacing(4);tag=_lbl(title,'ovPickTag');tag.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents,True);bar.addWidget(tag);bar.addStretch(1)
        button=QPushButton('⋯');button.setObjectName('ovControl');button.setFixedSize(26,26);button.setToolTip('Opzioni · ruoli avversari · chiudi');button.setAccessibleName('Opzioni panoramica');button.clicked.connect(lambda checked=False,b=button:self._options(b));bar.addWidget(button)
        header.setToolTip('Trascina per spostare · doppio clic per riagganciare');return header
    def _options(self,button):
        menu=QMenu(self);mode_menu=menu.addMenu('Consiglio')
        for i in range(self.mode.count()):
            role=self.mode.itemData(i);act=mode_menu.addAction(self.mode.itemText(i));act.setCheckable(True);act.setChecked(role==(self._mode or self.mode.currentData()))
            act.triggered.connect(lambda checked=False,r=role:self._change_mode(r))
        if not self.preview:
            for role,title in [('adc','ADC avversario'),('support','Support avversario')]:
                combo=self.role_boxes[role];sub=menu.addMenu(title);sub.setEnabled(combo.isEnabled())
                for i in range(combo.count()):
                    act=sub.addAction(combo.itemText(i));act.setCheckable(True);act.setChecked(i==combo.currentIndex());act.triggered.connect(lambda checked=False,r=role,champion=combo.itemData(i):self._correct_role(r,champion))
            menu.addSeparator()
            for title,callback in [('Analisi del primo pick',self._first_detail),('Apri BotLane IQ',self.open_main.emit),('Riaggancia al client',self._redock)]:
                menu.addAction(title).triggered.connect(lambda checked=False,cb=callback:cb())
        menu.addSeparator();menu.addAction('Chiudi anteprima' if self.preview else 'Nascondi fino alla prossima draft').triggered.connect(lambda checked=False:self._dismiss())
        self._menu=menu
        try:menu.exec(button.mapToGlobal(button.rect().bottomLeft()))
        finally:self._menu=None;menu.deleteLater()
    def _correct_role(self,role,champion):
        combo=self.role_boxes[role];index=combo.findData(champion)
        if combo.isEnabled() and index>=0:combo.setCurrentIndex(index)
    def _change_mode(self,mode):
        if self.preview:
            self.update_results(self._rows or [],self._names,mode,self._empty or '')
        else:self.mode.setCurrentIndex(self.mode.findData(mode))
    def _matchups(self):
        if not self.preview and self._rows:self.all_requested.emit()
    def _detail(self,index):
        if not self.preview and self._rows and 0<=index<len(self._rows):self.detail_requested.emit(index,self._rows)
    def _first_detail(self):self._detail(0)
    def _detach(self):self.detached=True
    def reset_dock(self):self.detached=self.preview
    def _redock(self):
        if not self.preview:self.reset_dock();self.redock_requested.emit()
    def _dismiss(self):self.hide();self.dismissed.emit()
    def closeEvent(self,event):self._dismiss();event.ignore()
    def clear_content(self):
        if self._menu is not None:self._menu.close()
        self._roles_key=None
        for role,combo in self.role_boxes.items():
            combo.blockSignals(True);combo.clear();combo.addItem('—',None);combo.setEnabled(False);combo.blockSignals(False)
            _text(self.role_labels[role],'ADC avv.' if role=='adc' else 'SUP avv.')
        self.enemy_controls.hide();self.ally_text.clear();self.ally_text.hide();_text(self.draft_caption,'Draft')
        self.update_results([],{},self._mode or 'duo','In attesa dei pick')

    def update_roles(self,role_fields,role_labels,mode,ally_text):
        role_key=(mode,ally_text,tuple((role,tuple((field.itemText(i),field.itemData(i)) for i in range(field.count())),field.currentData(),field.isEnabled(),field.toolTip(),role_labels[role].text(),role_labels[role].toolTip()) for role,field in role_fields.items()))
        if role_key==self._roles_key:return
        self._roles_key=role_key
        if self.mode.currentData()!=mode:
            self.mode.blockSignals(True);self.mode.setCurrentIndex(self.mode.findData(mode));self.mode.blockSignals(False)
        _text(self.ally_text,ally_text);self.ally_text.hide();has_enemy=False;known=0
        for role,original in role_fields.items():
            target=self.role_boxes[role];entries=[(original.itemText(i),original.itemData(i)) for i in range(original.count())]
            # Keep the automatic value short; tooltip explains its meaning.
            if entries:
                text,champion=entries[0];entries[0]=(text.removeprefix('Auto · ')+' · Auto' if text.startswith('Auto · ') else 'Automatico',champion)
            old=[(target.itemText(i),target.itemData(i)) for i in range(target.count())]
            target.blockSignals(True)
            if [x[1] for x in old]!=[x[1] for x in entries]:
                target.clear()
                for text,champion in entries:target.addItem(_official_icon(champion),text,champion)
            elif entries and old[0][0]!=entries[0][0]:target.setItemText(0,entries[0][0])
            chosen=target.findData(original.currentData())
            if chosen>=0 and target.currentIndex()!=chosen:target.setCurrentIndex(chosen)
            enabled=original.isEnabled() and not self.preview
            if target.isEnabled()!=enabled:target.setEnabled(enabled)
            target.blockSignals(False);has_enemy=has_enemy or len(entries)>1
            state=role_labels[role].text();tip=state+' · '+role_labels[role].toolTip()
            # Explicit automatic entry remains available for reversing a correction.
            target.setToolTip('Correzione del ruolo · prima voce = assegnazione automatica\n'+tip)
            cap=self.role_labels[role];cap.setToolTip(tip)
            confirmed=state in ('Corretto','Stima alta','Stima media');known+=int(confirmed)
            suffix='  ✓' if state=='Corretto' else '  ·' if confirmed else '  ?'
            _text(cap,('ADC avv.' if role=='adc' else 'SUP avv.')+suffix)
            style='color: '+('#d8b27f' if not confirmed else '#a6c7bb')+';'
            if cap.styleSheet()!=style:cap.setStyleSheet(style)
        self.enemy_controls.hide()
        if not self.preview:_text(self.draft_caption,overview_caption(has_enemy,known))


    def update_results(self,rows,names,mode,empty_message):
        if self._rows is rows and self._mode==mode and self._empty==empty_message:return
        self._rows=rows;self._mode=mode;self._empty=empty_message;self._names=names
        key=result_view_key(rows,names,mode,empty_message,advisory_summary)
        if key==self._view_key:return
        self._view_key=key
        _visible(self.empty_card,not rows);_visible(self.hero_card,bool(rows));_visible(self.footer,bool(rows));_visible(self.alternative_panel,len(rows)>1)
        for i,row in enumerate(self.alternatives,1):_visible(row,len(rows)>i)
        if not rows:
            _text(self.empty_label,empty_message or 'In attesa dei pick');self.empty_label.setToolTip(empty_message);self.hero_art.set_champions(());return
        first=rows[0];ids,name=candidate_title(first,names,mode);advice=advisory_summary(first)
        self.hero_art.set_champions(ids);self.hero_name.set_names([names.get(c,c) for c in ids]);_text(self.hero_score,f"{first['score']:.1f}")
        _text(self.score_caption,'/100');self.score_caption.setToolTip('Indice strategico 0–100; non è un win rate.')
        profiles=profile_rows(first,mode)
        for role,(widget,role_label,result,recent) in self.profile_fields.items():
            row=profiles.get(role);_visible(widget,row is not None)
            if row:
                _text(result,row[0]);_text(recent,row[1]);widget.setToolTip(row[2]);_visible(role_label,mode=='duo')
        _visible(self.profiles_widget,bool(profiles));self.strength.set_full_text(advice['strength']);self.risk.set_full_text(advice['risk'])
        self.strength.setToolTip(advice['strength']+'\nRischio: '+advice['risk']);self.hero_card.setToolTip('Indice 0–100 · non win rate. Rischio: '+advice['risk'])
        for (label_text,points,tip),(caption,bar,value) in zip(overview_breakdown(first),self.metrics):
            _text(caption,label_text);bar.set_value(points);_text(value,'—' if points is None else f'{points:+.1f}')
            value.setStyleSheet('color:'+('#56ca9a' if points is not None and points>0 else '#e77b89' if points is not None and points<0 else '#d3d5de')+';')
            for widget in (caption,bar,value):widget.setToolTip(tip+' Punti di indice; scala grafica fissa ±8. Altri termini in Analisi.')
        for i,row in enumerate(self.alternatives,1):
            if len(rows)>i:row.set_candidate(rows[i],names,mode)
