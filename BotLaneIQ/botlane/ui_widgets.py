"""Editorial desktop widgets. Advice always comes from the existing engine."""
from __future__ import annotations

from pathlib import Path
from PySide6.QtCore import Qt, QRectF, Signal
from PySide6.QtGui import QPainter, QPainterPath, QColor, QPixmap, QFont
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget, QSizePolicy

ASSETS = Path(__file__).resolve().parents[1] / 'data'

# Paths are resolved on this installation, including after moving a portable app.
STYLE = """
QMainWindow, QDialog { background: #101112; color: #f3f0e9; }
QWidget { color: #eeece6; font-family: 'Segoe UI'; font-size: 13px; }
QWidget#pickBody, QWidget#pickPage, QWidget#settingsBody, QStackedWidget { background: #101112; }
QLabel { background: transparent; }
QLabel#brand { color: #f3f0e9; font-size: 20px; font-weight: 700; letter-spacing: 1.4px; }
QLabel#brandCaption { color: #8e918c; font-size: 11px; }
QLabel#eyebrow { color: #a4a69e; font-size: 11px; font-weight: 600; letter-spacing: .8px; }
QLabel#pageTitle { font-size: 24px; font-weight: 650; color: #f3f0e9; }
QLabel#muted { color: #a3a59f; }
QFrame#clientStatus { background: #1b1e20; border: 1px solid #34393c; border-radius: 6px; }
QLabel#statusPill { color: #f0eee8; font-size: 15px; font-weight: 650; }
QLabel#lockedChampion { font-size: 15px; font-weight: 600; color: #f0eee8; }
QLabel#emptyTitle { font-size: 19px; font-weight: 550; color: #b6b9b5; }
QLabel#roleConfidence { color: #acafa6; font-size: 12px; }
QLabel#small, QLabel#inferenceNotice { font-size: 12px; color: #a3a59e; }
QLabel#sectionCaption { color: #d3b575; font-size: 11px; font-weight: 650; letter-spacing: .6px; }
QLabel#reason { color: #eeeae0; font-size: 15px; }
QLabel#risk { color: #c8c6bc; font-size: 13px; }
QLabel#rank { color: #777b75; font-size: 22px; font-weight: 500; }
QLabel#score { font-size: 21px; font-weight: 600; color: #d4ae69; }
QLabel#championName { font-size: 24px; font-weight: 650; color: #f5f2ea; }
QLabel#alternativeName { font-size: 17px; font-weight: 600; color: #e8e5dc; }
QLabel#metric { color: #c0c2b9; font-size: 12px; }
QFrame#topBar { background: #151617; border-bottom: 1px solid #2d302f; }
QFrame#contextBand { background: #17191a; border: 1px solid #2a2d2b; border-radius: 5px; }
QFrame#contextCard { background: transparent; border-right: 1px solid #2b2e2c; }
QFrame#lastContext { background: transparent; border: none; }
QFrame#primaryCard { background: #191b1c; border: 1px solid #393d38; border-radius: 5px; }
QFrame#alternativeCard { background: #151718; border-bottom: 1px solid #2b2f2b; border-radius: 0px; }
QFrame#alternativeCard:hover { background: #1b1e1e; }
QFrame#identityPanel { background: #1e2020; border-right: 1px solid #343833; }
QFrame#rule { background: #30342f; border: none; max-height: 1px; min-height: 1px; }
QPushButton { background: #222525; border: 1px solid #383d37; border-radius: 4px; padding: 7px 12px; color: #e9e7de; }
QPushButton:hover { background: #2b302c; border-color: #727666; }
QPushButton:pressed { background: #343a32; }
QPushButton:checked { background: #353127; color: #e5c27e; border-color: #a58c58; }
QPushButton:focus { border-color: #d4ae69; }
QPushButton#primaryAction { background: #d4ae69; color: #171a17; font-weight: 650; border-color: #d4ae69; }
QPushButton#primaryAction:hover { background: #e0be82; }
QPushButton#quiet { background: transparent; border: 1px solid #373c35; }
QPushButton#textAction { background: transparent; border: none; color: #d3b575; padding: 5px 3px; }
QPushButton#textAction:hover { color: #f2d69f; }
QPushButton:disabled { color: #6b7168; background: #181b18; border-color: #2b3029; }
QLineEdit, QComboBox, QSpinBox { background: #111414; color: #e9e7de; border: 1px solid #383e37; border-radius: 4px; padding: 7px 9px; min-height: 17px; selection-background-color: #686044; }
QComboBox { padding-right: 27px; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border-color: #bc9e61; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: top right; border: none; width: 25px; }
QComboBox::down-arrow { image: url("__DOWN__"); width: 10px; height: 7px; }
QComboBox QAbstractItemView { background: #202421; color: #eee9df; border: 1px solid #59604f; selection-background-color: #3a4135; padding: 4px; }
QLineEdit:disabled, QComboBox:disabled { color: #868e80; border-color: #30362d; background: #181c17; }
QSpinBox::up-button, QSpinBox::down-button { width: 18px; border: none; background: #232820; }
QSpinBox::up-arrow { image: url("__UP__"); width: 8px; height: 5px; }
QSpinBox::down-arrow { image: url("__DOWN__"); width: 8px; height: 5px; }
QCheckBox { spacing: 9px; padding: 6px 0; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid #69705e; border-radius: 3px; background: #171b15; }
QCheckBox::indicator:checked { background: #d4ae69; border-color: #d4ae69; image: url("__CHECK__"); }
QGroupBox { border: 1px solid #363c31; border-radius: 5px; margin-top: 20px; padding: 18px 12px 12px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; color: #c9ccbe; }
QTabWidget::pane { border: 1px solid #343a30; border-radius: 4px; background: #151a13; }
QTabBar::tab { background: #171b15; color: #969d8f; padding: 11px 16px; margin-right: 3px; }
QTabBar::tab:selected { background: #252b20; color: #e0c58f; border-bottom: 2px solid #d4ae69; }
QTextEdit, QListWidget, QTableWidget { background: #151a13; color: #d9dece; border: 1px solid #363e30; border-radius: 4px; padding: 6px; selection-background-color: #3a4531; gridline-color: #2e3827; }
QHeaderView::section { background: #272e21; color: #d3d9c6; border: none; padding: 9px; }
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { width: 9px; background: transparent; margin: 3px; }
QScrollBar::handle:vertical { background: #4a5142; border-radius: 2px; min-height: 28px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QStatusBar { color: #929a88; font-size: 11px; background: #101112; border-top: 1px solid #282e22; }
QToolTip { color: #ecebdd; background: #262c20; border: 1px solid #687054; padding: 8px; }
""".replace('__DOWN__',(ASSETS/'ui/chevron-down.svg').as_posix()).replace('__UP__',(ASSETS/'ui/chevron-up.svg').as_posix()).replace('__CHECK__',(ASSETS/'ui/check.svg').as_posix())


def label(text='', name=None, wrap=False):
    item=QLabel(str(text));item.setTextFormat(Qt.TextFormat.PlainText)
    if name:item.setObjectName(name)
    if wrap:item.setWordWrap(True)
    return item


def rule():
    item=QFrame();item.setObjectName('rule');return item


class Portrait(QWidget):
    """Offline champion portrait, kept crisp even at small sizes."""
    def __init__(self,size=56,parent=None):
        super().__init__(parent)
        self.setFixedSize(size,size);self.champion=None;self._pixmap=QPixmap();self._name=''
    def set_champion(self,champion,name=''):
        resolved=name or champion or '?'
        if champion==self.champion and resolved==self._name:return
        self.champion=champion;self._name=resolved
        self._pixmap=QPixmap(str(ASSETS/'portraits'/f'{champion}.png')) if champion else QPixmap()
        self.setToolTip(name or champion or 'Pick non ancora noto');self.setAccessibleName(name or champion or 'Campione da scegliere');self.update()
    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect=QRectF(self.rect()).adjusted(1,1,-1,-1);path=QPainterPath();path.addRoundedRect(rect,4,4);p.setClipPath(path)
        p.fillRect(self.rect(),QColor('#252b24'))
        if not self._pixmap.isNull():
            pix=self._pixmap.scaled(self.size(),Qt.AspectRatioMode.KeepAspectRatioByExpanding,Qt.TransformationMode.SmoothTransformation)
            p.drawPixmap((self.width()-pix.width())//2,(self.height()-pix.height())//2,pix)
        else:
            p.setPen(QColor('#829078'));font=QFont('Segoe UI',max(16,self.width()//4));p.setFont(font)
            p.drawText(self.rect(),Qt.AlignmentFlag.AlignCenter,self._name[:2] if self.champion else '–')
        p.setClipping(False);p.setPen(QColor('#515b47'));p.drawRoundedRect(rect,4,4)


class ChampionArtwork(QWidget):
    """One bounded original splash; no page-wide texture or artificial fade."""
    def __init__(self,champion,parent=None):
        super().__init__(parent)
        self._pixmap=QPixmap(str(ASSETS/'splashes'/f'{champion}.jpg')) if champion else QPixmap()
        self.setMinimumHeight(182);self.setMaximumHeight(205)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding)
        self.setAccessibleName('Illustrazione ufficiale di '+str(champion or 'campione'))
    def paintEvent(self,event):
        p=QPainter(self);p.fillRect(self.rect(),QColor('#222923'))
        if self._pixmap.isNull():return
        pix=self._pixmap.scaled(self.size(),Qt.AspectRatioMode.KeepAspectRatioByExpanding,Qt.TransformationMode.SmoothTransformation)
        p.drawPixmap((self.width()-pix.width())//2,0,pix)


def advisory_summary(item):
    """Render evidence without changing scores or inventing confidence."""
    evidence=item.get('rule_evidence',[])
    good_rules=sorted((r for r in evidence if r.get('applied_points',0)>0),key=lambda r:r.get('applied_points',0),reverse=True)
    bad_rules=sorted((r for r in evidence if r.get('applied_points',0)<0),key=lambda r:r.get('applied_points',0))
    positives=sorted((t for t in item.get('terms',[]) if t.get('points',0)>0 and t.get('group') not in ('personal','limit')),key=lambda t:t.get('points',0),reverse=True)
    negatives=sorted((t for t in item.get('terms',[]) if t.get('points',0)<0),key=lambda t:t.get('points',0))
    strength=(good_rules[0].get('text') if good_rules else None) or (positives[0]['label'] if positives else 'Nessun vantaggio specifico rilevato con questi dati.')
    conditions=good_rules[0].get('conditions',[]) if good_rules else []
    risk=(bad_rules[0].get('text') if bad_rules else None) or (good_rules[0].get('caution') if good_rules else None) or (negatives[0]['label'] if negatives else ('Il draft incompleto può cambiare questa valutazione.' if item.get('known_slots',0)<4 else 'Le condizioni delle abilità vanno verificate prima di cercare lo scambio.'))
    return {'strength':strength,'risk':risk,'conditions':conditions}


def profile_text(item,role,compact=False):
    profile=item.get('personal_profiles',{}).get(role);title='Tuo '+('ADC' if role=='adc' else 'support')
    if profile and profile.get('score') is not None:
        confidence={'LOW':'bassa','MEDIUM':'media','HIGH':'alta'}.get(profile.get('confidence'),'non disponibile')
        return f"{title}: {profile['score']:.1f} · {profile.get('matches',0)} partite · affidabilità {confidence}"
    if profile:return f"{title}: {profile.get('matches',0)} partite · indice non disponibile"
    return f"{title}: storico insufficiente"


def metric_text(item,key):
    complete=item.get('known_slots',0)>=4 if key=='matchup' else bool(item.get('adc') and item.get('support'))
    if not complete:return 'Matchup da completare' if key=='matchup' else 'Partner non noto'
    if key=='synergy' and item.get('lane_plan',{}):
        route=item['lane_plan'].get('own_route')
        return {'engage':'Piano: ingaggio','poke':'Piano: poke','extended':'Piano: DPS'}.get(route,'Piano comune')
    points=sum(t.get('points',0) for t in item.get('terms',[]) if t.get('group')==key or (t.get('group')=='mechanics' and str(t.get('rule_id','')).startswith('synergy:' if key=='synergy' else 'counter:')))
    return ('Matchup' if key=='matchup' else 'Sinergia')+' '+format(points,'+.1f')+' pt'


class RecommendationCard(QFrame):
    clicked=Signal(int)
    def __init__(self,item,index,names,mode,primary=False,parent=None):
        super().__init__(parent);self.item=item;self.index=index;self.setObjectName('primaryCard' if primary else 'alternativeCard')
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Minimum)
        self.roles=['adc','support'] if mode=='duo' else [mode]
        visible=[r for r in self.roles if item.get(r)]
        title=' + '.join(names.get(item[r],item[r]) for r in visible) or 'Pick da completare'
        partner=item.get('support' if mode=='adc' else 'adc')
        subtitle='ADC + support' if mode=='duo' else 'Con '+names.get(partner,partner) if partner else 'Partner da scegliere'
        advice=advisory_summary(item)
        self.setAccessibleName(('Prima proposta: ' if primary else 'Alternativa: ')+title)
        if primary:
            box=QHBoxLayout(self);box.setContentsMargins(0,0,0,0);box.setSpacing(0)
            identity=QFrame();identity.setObjectName('identityPanel');identity_layout=QVBoxLayout(identity);identity_layout.setContentsMargins(0,0,0,0);identity_layout.setSpacing(0)
            hero=item.get('adc' if mode=='duo' else mode)
            identity_layout.addWidget(ChampionArtwork(hero),1)
            identity_bottom=QWidget();identity_row=QHBoxLayout(identity_bottom);identity_row.setContentsMargins(15,13,15,13);identity_row.setSpacing(9)
            for role in visible:
                portrait=Portrait(36);portrait.set_champion(item[role],names.get(item[role],item[role]));identity_row.addWidget(portrait)
            titles=QVBoxLayout();titles.setSpacing(3);titles.addWidget(label(title,'championName',True));titles.addWidget(label(subtitle,'small'));identity_row.addLayout(titles,1)
            identity_layout.addWidget(identity_bottom);box.addWidget(identity,3)
            content=QWidget();body=QVBoxLayout(content);body.setContentsMargins(22,16,22,15);body.setSpacing(8)
            heading=QHBoxLayout();heading.addWidget(label('01  ·  CONSIGLIATO','sectionCaption'));heading.addStretch()
            heading.addWidget(label('Strategia' if item.get('reference_ranking_applied') else 'Indice','small'));score=label(f"{item['score']:.1f}",'score');score.setToolTip('Indice strategico euristico su scala 0–100. Non è win rate o probabilità di vittoria.');heading.addWidget(score);body.addLayout(heading)
            body.addWidget(label(advice['strength'],'reason',True))
            body.addWidget(label('Rischio · '+advice['risk'],'risk',True))
            body.addStretch(1);body.addWidget(rule())
            metrics=QHBoxLayout();metrics.addWidget(label(metric_text(item,'matchup'),'metric'));metrics.addWidget(label(metric_text(item,'synergy'),'metric'));metrics.addStretch();body.addLayout(metrics)
            for role in self.roles:
                familiar=item.get('familiarity',{}).get(role)
                summary=profile_text(item,role)
                if familiar:summary+=' · '+str(familiar['recent90'])+' / 90g'
                personal=label(summary,'small',True);personal.setToolTip('Rendimento relativo alla cronologia dello stesso giocatore e ruolo; il numero non rappresenta una percentuale di vittoria.');body.addWidget(personal)
            footer=QHBoxLayout();footer.addStretch()
            button=QPushButton('Analisi');button.setObjectName('primaryAction');button.setToolTip('Interazioni, condizioni, confronto, dati e fonti');button.clicked.connect(lambda:self.clicked.emit(index));footer.addWidget(button);body.addLayout(footer)
            box.addWidget(content,7)
        else:
            box=QHBoxLayout(self);box.setContentsMargins(16,12,16,12);box.setSpacing(14)
            rank=label(f'{index+1:02d}','rank');rank.setFixedWidth(28);box.addWidget(rank)
            for role in visible:
                portrait=Portrait(42);portrait.set_champion(item[role],names.get(item[role],item[role]));box.addWidget(portrait)
            identity=QWidget();identity.setMinimumWidth(180);identity_layout=QVBoxLayout(identity);identity_layout.setContentsMargins(0,0,0,0);identity_layout.setSpacing(3)
            identity_layout.addWidget(label(title,'alternativeName',True));identity_layout.addWidget(label(subtitle,'small',True));box.addWidget(identity,3)
            explanation=label(advice['strength'],'muted',True);explanation.setToolTip(advice['risk']);box.addWidget(explanation,5)
            score=label(f"{item['score']:.1f}",'score');score.setToolTip('Indice strategico su scala 0–100; non è una probabilità.');box.addWidget(score)
            button=QPushButton('Analisi');button.setObjectName('quiet');button.clicked.connect(lambda:self.clicked.emit(index));box.addWidget(button)
