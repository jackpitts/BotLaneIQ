"""Essential Qt Widgets desktop. Application logic lives in AppService."""
from __future__ import annotations
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys
import time
try:
    from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
    from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
    from PySide6.QtWidgets import (QApplication,QAbstractItemView,QCheckBox,QComboBox,
        QDialog,QDialogButtonBox,QFileDialog,QFormLayout,QGroupBox,QHBoxLayout,QHeaderView,
        QLabel,QLineEdit,QListWidget,QListWidgetItem,QMainWindow,QMessageBox,QPushButton,
        QSpinBox,QSplitter,QTabWidget,QTableWidget,QTableWidgetItem,QTextEdit,QVBoxLayout,QWidget,
        QFrame,QScrollArea,QStackedWidget,QSizePolicy,QLayout)
except ImportError:
    raise SystemExit("PySide6 non disponibile. Per eseguire il sorgente, installa le dipendenze con: python -m pip install -r requirements.txt") from None
from botlane.app_service import AppService, VERSION, default_data_dir
from botlane.riot_client import PLATFORM_REGIONS
from botlane.ui_widgets import STYLE, Portrait, RecommendationCard, label as ui_label
from botlane.client_status import client_status
from botlane.overview import OverviewWindow
from botlane.overview_layout import active_draft, dock_panel, demo_overview_rows
from botlane.overview_native import LeagueWindowTracker

def _date(value):
    try:return datetime.fromtimestamp(float(value)/1000).strftime('%d/%m/%Y %H:%M') if value else '—'
    except (ValueError,TypeError,OverflowError,OSError):return '—'

def _safe_json(value):
    private={'api_key','password','puuid','summonerid','authorization','x-riot-token','_api_key'}
    def clean(item):
        if isinstance(item,dict):return {k:clean(v) for k,v in item.items() if str(k).lower() not in private}
        if isinstance(item,(list,tuple)):return [clean(v) for v in item]
        if isinstance(item,str):return re.sub(r'RGAPI-[A-Za-z0-9-]+','[chiave rimossa]',item)
        return item
    return json.dumps(clean(value),ensure_ascii=False,indent=2,default=str)

def _button(text,callback,name=None):
    item=QPushButton(text)
    if name:item.setObjectName(name)
    item.clicked.connect(callback)
    return item

def _select(combo,value):
    index=combo.findData(value)
    if index>=0:combo.setCurrentIndex(index)

class TaskWorker(QThread):
    succeeded=Signal(object)
    failed=Signal(str)
    def __init__(self,function,parent=None):
        super().__init__(parent);self.function=function
    def run(self):
        try:
            if self.isInterruptionRequested():return
            result=self.function()
            if not self.isInterruptionRequested():self.succeeded.emit(result)
        except Exception as exc:
            self.failed.emit(re.sub(r'RGAPI-[A-Za-z0-9-]+','[chiave rimossa]',str(exc)) or 'Operazione non riuscita.')
        finally:self.function=None

class PoolDialog(QDialog):
    def __init__(self,service,player_id,role,parent=None):
        super().__init__(parent)
        self.service,self.player_id,self.role=service,player_id,role
        state=service.state();player=next(p for p in state['players'] if p['id']==player_id)
        self.setWindowTitle('Pool '+role+' · '+player['display_name']);self.resize(440,560)
        layout=QVBoxLayout(self)
        self.enabled=QCheckBox('Limita i suggerimenti ai campioni selezionati')
        self.enabled.setChecked(player['pools'][role]['enabled']);layout.addWidget(self.enabled)
        self.items=QListWidget();layout.addWidget(self.items)
        selected=set(player['pools'][role]['champions'])
        for c in sorted(state['catalogue'],key=lambda x:x['name']):
            if role not in c['roles'] and not (role=='adc' and 'apc' in c['roles']):continue
            item=QListWidgetItem(c['name']);item.setData(Qt.ItemDataRole.UserRole,c['id'])
            item.setFlags(item.flags()|Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if c['id'] in selected else Qt.CheckState.Unchecked)
            self.items.addItem(item)
        self.note=QLabel();self.note.setWordWrap(True);layout.addWidget(self.note)
        layout.addWidget(_button('Proponi dallo storico recente',self.suggest))
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save);buttons.rejected.connect(self.reject);layout.addWidget(buttons)
    def suggest(self):
        try:
            profiles=self.service.performance(self.player_id)['profiles']
            suggested={p['champion'] for p in profiles if p['role']==self.role and p.get('suggested_pool')}
            if not suggested:
                self.note.setText('Dati recenti insufficienti. Puoi selezionare i campioni senza assegnare voti.');return
            for n in range(self.items.count()):
                item=self.items.item(n)
                item.setCheckState(Qt.CheckState.Checked if item.data(Qt.ItemDataRole.UserRole) in suggested else Qt.CheckState.Unchecked)
            self.note.setText("Proposta basata sull'uso recente, modificabile. Non è una graduatoria di bravura.")
        except Exception as exc:self.note.setText(str(exc))
    def save(self):
        try:
            values=[self.items.item(n).data(Qt.ItemDataRole.UserRole) for n in range(self.items.count())
                    if self.items.item(n).checkState()==Qt.CheckState.Checked]
            self.service.save_pool(self.player_id,self.role,values,self.enabled.isChecked());self.accept()
        except Exception as exc:self.note.setText(str(exc))

class Window(QMainWindow):
    def __init__(self,service=None,*,dialogs=True):
        super().__init__()
        self.service=service or AppService();self.dialogs=dialogs;self.last_error=None
        self._loading=False;self._job_id=None;self._workers=set();self._closing=False
        self._performance_rows=[];self._recommendation_rows=[];self._duo_rows=[]
        self._lcu_busy=False;self._lcu_snapshot=None;self._lcu_signature=None;self._lcu_managed=False
        self._lcu_generation=0;self._lcu_snapshot_at=0.0;self._evaluation_generation=0
        self._live_taken=[];self._live_queue=None;self._live_missing_allies=[]
        self._applying_live=False;self._role_inference={};self._overview_preview=None;self._rendered_cards=[];self._last_visible_enemies=set();self._status_key='waiting';self._unsupported_allies={}
        self.setWindowTitle('BotLane IQ '+VERSION);self.setMinimumSize(980,650)
        brand_dir=Path(__file__).resolve().parent/'data'/'brand'
        self.setWindowIcon(QIcon(str(brand_dir/'app.ico' if (brand_dir/'app.ico').exists() else brand_dir/'mark.png')))
        screen=QApplication.primaryScreen();available=screen.availableGeometry() if screen else None
        self.resize(min(1260,max(980,available.width()-48)) if available else 1260,min(840,max(650,available.height()-48)) if available else 840)
        self.setStyleSheet(STYLE)
        shell=QWidget();shell_layout=QVBoxLayout(shell);shell_layout.setContentsMargins(0,0,0,0);shell_layout.setSpacing(0)
        header=QFrame();header.setObjectName('topBar');bar=QHBoxLayout(header);bar.setContentsMargins(24,12,24,12);bar.setSpacing(12)
        self.brand_logo=QLabel();self.brand_logo.setFixedSize(34,34);self.brand_logo.setObjectName('brandLogo')
        brand_pixmap=QPixmap(str(brand_dir/'mark.png'))
        if not brand_pixmap.isNull():self.brand_logo.setPixmap(brand_pixmap.scaled(34,34,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
        self.brand_logo.setVisible(not brand_pixmap.isNull());bar.addWidget(self.brand_logo)
        brand=QVBoxLayout();brand.setSpacing(0);brand.addWidget(ui_label('BOTLANE IQ','brand'));bar.addLayout(brand);bar.addStretch()
        self.status_panel=QFrame();self.status_panel.setObjectName('clientStatus');status_row=QHBoxLayout(self.status_panel);status_row.setContentsMargins(14,8,16,8);status_row.setSpacing(10)
        self.status_dot=QFrame();self.status_dot.setObjectName('clientDot');self.status_dot.setFixedSize(10,10);status_row.addWidget(self.status_dot,0,Qt.AlignmentFlag.AlignVCenter)
        self.connection_status=ui_label('In attesa di League','statusPill');status_row.addWidget(self.connection_status,0,Qt.AlignmentFlag.AlignVCenter);bar.addWidget(self.status_panel)
        self.set_client_status('waiting')
        self.overview_button=_button('Panoramica',self.toggle_overview,'openOverview');self.overview_button.setEnabled(False);self.overview_button.hide();bar.addWidget(self.overview_button)
        self.settings_button=_button('Impostazioni',self.toggle_settings,'openSettings');bar.addWidget(self.settings_button);shell_layout.addWidget(header)
        self.pages=QStackedWidget();self.pages.setObjectName('mainPages');shell_layout.addWidget(self.pages,1)
        self.pick_page=QWidget();self.pick_page.setObjectName('pickPage');self.pages.addWidget(self.pick_page)
        settings_page=QWidget();settings_layout=QVBoxLayout(settings_page);settings_layout.setContentsMargins(26,22,26,22)
        settings_layout.addWidget(ui_label('Impostazioni','pageTitle'))
        self.tabs=QTabWidget();self.tabs.setObjectName('settingsTabs');settings_layout.addWidget(self.tabs,1);self.pages.addWidget(settings_page)
        self.setCentralWidget(shell)
        self._build_draft();self._build_accounts();self._build_performance();self._build_duo();self._build_data()
        self.overview=OverviewWindow();self._overview_tracker=LeagueWindowTracker();self._overview_placement=None;self._overview_side=None
        self._overview_dismissed=False;self._overview_force=False;self._overview_active=False
        self.overview.dismissed.connect(self.dismiss_overview);self.overview.open_main.connect(self.open_from_overview)
        self.overview.redock_requested.connect(self.redock_overview)
        self.overview.role_changed.connect(self.correct_from_overview);self.overview.mode_changed.connect(self.mode_from_overview)
        self.overview.detail_requested.connect(self.detail_from_overview);self.overview.all_requested.connect(self.all_from_overview)
        # Layout/content and native geometry are separate: moving the client does
        # not rebuild cards, reread artwork or issue a new client/API request.
        self.overview_timer=QTimer(self);self.overview_timer.setInterval(180);self.overview_timer.timeout.connect(self.refresh_overview);self.overview_timer.start()
        self.overview_motion_timer=QTimer(self);self.overview_motion_timer.setTimerType(Qt.TimerType.PreciseTimer);self.overview_motion_timer.setInterval(16);self.overview_motion_timer.timeout.connect(self.track_overview)
        self.timer=QTimer(self);self.timer.setInterval(350);self.timer.timeout.connect(self.poll_sync)
        self.lcu_timer=QTimer(self);self.lcu_timer.setInterval(3000);self.lcu_timer.timeout.connect(self.poll_lcu)
        self.draft_timer=QTimer(self);self.draft_timer.setSingleShot(True);self.draft_timer.setInterval(220);self.draft_timer.timeout.connect(self.auto_calculate)
        self.refresh_state(initial=True)
        self.restore_client_settings()
        self.statusBar().hide()

    def _active_overview(self):
        return not self._closing and active_draft(self._lcu_snapshot,self._lcu_managed,time.monotonic()-self._lcu_snapshot_at,self._status_key)

    def _reset_overview_session(self):
        if not hasattr(self,'overview'):return
        was_active=self._overview_active or self.overview.isVisible()
        self.overview.hide();self.overview_motion_timer.stop();self.overview.reset_dock();self._overview_placement=None;self._overview_side=None;self._overview_active=False
        self._overview_force=False;self._overview_dismissed=False;self.overview_button.setEnabled(False);self.overview_button.hide()
        # Clear once per transition, not every timer tick while the client is idle.
        if was_active:self.overview.clear_content()

    def dismiss_overview(self):
        self._overview_dismissed=True;self._overview_force=False;self.overview.hide();self.overview_motion_timer.stop();self._overview_placement=None

    def toggle_overview(self):
        if not self._active_overview():return
        if self.overview.isVisible():self.dismiss_overview();return
        self._overview_dismissed=False;self._overview_force=True;self.overview.reset_dock();self._overview_placement=None
        self.refresh_overview()

    def redock_overview(self):
        self._overview_placement=None;self._overview_side=None;self.refresh_overview()

    def open_from_overview(self):
        self.overview.hide();self._overview_force=False;self._overview_placement=None
        self.showNormal();self.raise_();self.activateWindow()

    def detail_from_overview(self,index,rows):
        if not self._active_overview() or not 0<=index<len(rows):return
        self.open_from_overview();self.open_pick_details(index,rows)

    def all_from_overview(self):
        if not self._active_overview():return
        self.open_from_overview();self.show_all_results()

    def correct_from_overview(self,role,champion):
        if not self._active_overview() or role not in ('adc','support'):return
        field=self.live_enemy_adc if role=='adc' else self.live_enemy_support
        if champion is not None and champion not in self._last_visible_enemies:return
        _select(field,champion)
        self.refresh_overview()

    def mode_from_overview(self,mode):
        if self._active_overview() and mode in ('adc','support','duo'):
            _select(self.mode,mode);self.draft_timer.stop();self.auto_calculate();self.refresh_overview()

    def overview_preference_changed(self,*args):
        if self._loading:return
        self._overview_dismissed=False;self._overview_force=False
        self.persist_preferences();self.refresh_overview()

    def preview_overview(self):
        """An isolated visual demo, never a manual draft or a real advice source."""
        if self._active_overview():
            self._overview_dismissed=False;self._overview_force=True;self.refresh_overview();return
        if self._overview_preview is None:
            demo=OverviewWindow(preview=True);self._overview_preview=demo
            # These widgets are temporary and disconnected from the real draft.
            fields={role:QComboBox() for role in ('adc','support')}
            labels={role:QLabel('Stima alta') for role in fields}
            for role,champion in [('adc','Caitlyn'),('support','Lux')]:
                field=fields[role];field.addItem('Auto · '+champion,None);field.addItem(champion,champion);field.setEnabled(False)
            names={key:value['name'] for key,value in self.official.items()}
            demo.update_roles(fields,labels,'adc','');demo.update_results(demo_overview_rows(),names,'adc','')
        demo=self._overview_preview;screen=self.screen() or QApplication.primaryScreen()
        if screen and not demo.isVisible():
            area=screen.availableGeometry();demo.resize(min(286,area.width()),min(676,area.height()-16));demo.move(area.right()-demo.width()-12,area.top()+12)
        demo.show();demo.raise_()

    def refresh_overview(self):
        """Low-rate content synchronization. All moving is handled separately."""
        if not hasattr(self,'overview') or self._loading or self._closing:return
        active=self._active_overview()
        if not active:
            if self._overview_active or self.overview.isVisible():self._reset_overview_session()
            return
        if not self._overview_active:
            self._overview_active=True;self.overview_button.setEnabled(True);self.overview_button.show()
        if self._overview_preview is not None:self._overview_preview.hide()
        if self._overview_dismissed or not (self.overview_enabled.isChecked() or self._overview_force):
            self.overview.hide();self.overview_motion_timer.stop();return
        names={k:v['name'] for k,v in self.official.items()}
        ally=' + '.join(names.get(self._unsupported_allies.get(key) or self.champ_boxes[key].currentData(),self._unsupported_allies.get(key) or self.champ_boxes[key].currentData() or '') for key in ('ally_adc','ally_support')).strip(' +')
        self.overview.update_roles({'adc':self.live_enemy_adc,'support':self.live_enemy_support},{'adc':self.role_labels['enemy_adc'],'support':self.role_labels['enemy_support']},self.mode.currentData(),('Con '+ally if ally else ''))
        self.overview.update_results(self._recommendation_rows,names,self.mode.currentData(),self.empty_text.text())
        if not self.overview_motion_timer.isActive():self.overview_motion_timer.start()
        self.track_overview()

    def track_overview(self):
        """Fast, cheap positioning loop; no layout or artwork work on translations."""
        if self._closing or not self._active_overview():
            self._reset_overview_session();return
        if self._overview_dismissed or not (self.overview_enabled.isChecked() or self._overview_force):
            self.overview.hide();self.overview_motion_timer.stop();return
        try:target=self._overview_tracker.target()
        except Exception:target=None
        # If focus leaves League and this companion, hide automatic panels.
        # Poll more slowly while hidden; no expensive window discovery per frame.
        if target is None and not self._overview_force:
            self.overview.hide();self._overview_placement=None
            if self.overview_motion_timer.interval()!=100:self.overview_motion_timer.setInterval(100)
            return
        if target and not target.get('foreground_is_league') and not (self.overview.isVisible() or self._overview_force):
            if self.overview_motion_timer.interval()!=100:self.overview_motion_timer.setInterval(100)
            return
        # Native dragging detaches before the OS starts moving the panel. The
        # tracking loop then only checks visibility and cannot fight that drag.
        interval=100 if self.overview.detached or target is None else 16
        if self.overview_motion_timer.interval()!=interval:self.overview_motion_timer.setInterval(interval)
        if not self.overview.detached:
            if target:
                scale=max(.75,min(4,target['dpi']/96))
                placement=dock_panel(target['client'],target['work'],preferred=(round(286*scale),round(676*scale)),minimum_width=round(224*scale),gap=round(8*scale),previous_side=self._overview_side,size_step=max(1,round(8*scale)))
                self._overview_side=placement['side']
                key=(target['hwnd'],target['dpi'],placement['x'],placement['y'],placement['width'],placement['height'])
                changed=key!=self._overview_placement
                if changed or not self.overview.isVisible():
                    # No resize at all during a pure move. At a DPI change or
                    # genuinely narrower gutter, resize once to the new size.
                    desired=(max(210,round(placement['width']/scale)),max(240,round(placement['height']/scale)))
                    size_changed=self._overview_placement is None or self._overview_placement[1]!=key[1] or self._overview_placement[4:]!=key[4:]
                    if size_changed and (self.overview.width(),self.overview.height())!=desired:self.overview.resize(*desired)
                    if not self._move_overview_native(placement):
                        if self._overview_force:self._float_overview();self.overview.show()
                        else:self.overview.hide()
                        self._overview_placement=None;return
                    self._overview_placement=key
            else:self._float_overview()
        if not self.overview.isVisible():
            self.overview.show()
            if target and not self.overview.detached:self._move_overview_native(placement)

    def _move_overview_native(self,placement):
        try:return self._overview_tracker.move_panel(int(self.overview.winId()),placement['x'],placement['y'])
        except Exception:return False

    def _float_overview(self):
        screen=self.screen() or QApplication.primaryScreen()
        if not screen:return
        rect=screen.availableGeometry();self.overview.resize(min(286,rect.width()),min(676,rect.height()-16));self.overview.move(rect.left()+8,rect.top()+8)
        self._overview_placement=None;self.overview.detached=True

    def toggle_settings(self):
        settings=self.pages.currentIndex()==0;self.pages.setCurrentIndex(1 if settings else 0)
        self.settings_button.setText('Torna al draft' if settings else 'Impostazioni')
        self.statusBar().setVisible(settings)

    def set_client_status(self,key,tooltip=''):
        state=client_status(key);self._status_key=key
        self.connection_status.setText(state['label']);self.status_panel.setToolTip(tooltip or state['label'])
        self.status_panel.setAccessibleName('League of Legends · '+state['label'])
        self.status_dot.setStyleSheet('background: '+state['color']+'; border: none; border-radius: 5px;')
        self.connection_status.setToolTip(tooltip or state['label'])

    def open_draft_pool(self,role):
        pid=self.adc_player.currentData() if role=='adc' else self.support_player.currentData()
        if not pid:
            self.pages.setCurrentIndex(1);self.tabs.setCurrentIndex(0);self.settings_button.setText('Torna al draft');self.statusBar().show();return
        dialog=PoolDialog(self.service,pid,role,self)
        if dialog.exec()==QDialog.DialogCode.Accepted:self.refresh_state();self.schedule_calculate()
    def _tab(self,title):
        widget=QWidget();widget.setObjectName('settingsBody');layout=QVBoxLayout(widget);layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setWidget(widget);scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tabs.addTab(scroll,title);return layout
    def _build_accounts(self):
        layout=self._tab('Profili e storico')
        self.account_combo=QComboBox();self.account_combo.setObjectName('accountSelector')
        self.account_combo.currentIndexChanged.connect(self.load_account);layout.addWidget(self.account_combo)
        form=QFormLayout();self.display_name=QLineEdit();self.display_name.setObjectName('displayName')
        self.riot_id=QLineEdit();self.riot_id.setObjectName('riotId');self.riot_id.setPlaceholderText('Nome#TAG')
        self.platform=QComboBox();self.platform.setObjectName('platform')
        for p in PLATFORM_REGIONS:self.platform.addItem(p,p)
        form.addRow('Nome del profilo',self.display_name);form.addRow('Riot ID',self.riot_id);form.addRow('Server',self.platform);layout.addLayout(form)
        row=QHBoxLayout();row.addWidget(_button('Salva profilo',self.save_account,'saveAccount'))
        row.addWidget(_button('Pool ADC',lambda:self.open_pool('adc'),'adcPool'))
        row.addWidget(_button('Pool support',lambda:self.open_pool('support'),'supportPool'));row.addStretch();layout.addLayout(row)
        self.account_info=QLabel();self.account_info.setWordWrap(True);layout.addWidget(self.account_info)
        box=QGroupBox('Sincronizza partite ranked solo/duo');form=QFormLayout(box)
        self.api_key=QLineEdit();self.api_key.setObjectName('apiKey');self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key.setPlaceholderText("Chiave locale, conservata solo durante l'operazione")
        self.batch=QSpinBox();self.batch.setObjectName('batchSize');self.batch.setRange(1,1000);self.batch.setValue(100)
        self.offset=QSpinBox();self.offset.setObjectName('syncOffset');self.offset.setRange(0,1000000)
        self.offset.valueChanged.connect(self.show_sync_position)
        self.sync_cursor_info=QLabel();self.sync_cursor_info.setWordWrap(True)
        self.with_timelines=QCheckBox('Timeline + metriche corsia 15′ (automatico)');self.with_timelines.setChecked(True)
        row=QHBoxLayout();row.addWidget(self.api_key,1);row.addWidget(_button('Apri Developer Portal',self.open_developer_portal,'developerPortal'))
        form.addRow('Chiave API',row);form.addRow('Massimo partite nel lotto',self.batch)
        row=QHBoxLayout();row.addWidget(self.offset);row.addWidget(_button('Riparti dalle recenti (0)',self.reset_sync_position,'recentMatches'))
        form.addRow('Posizione di partenza',row);form.addRow(self.sync_cursor_info);form.addRow(self.with_timelines)
        row=QHBoxLayout();self.sync_button=_button('Sincronizza',self.start_sync,'startSync')
        self.cancel_button=_button('Interrompi',self.cancel_sync,'cancelSync');self.cancel_button.setEnabled(False)
        row.addWidget(self.sync_button)
        row.addWidget(self.cancel_button);form.addRow(row);layout.addWidget(box)
        self.sync_status=QLabel('Nessuna sincronizzazione eseguita. La copertura dipende dalle API Riot.');self.sync_status.setWordWrap(True);layout.addWidget(self.sync_status)
        self.sync_report=QTextEdit();self.sync_report.setReadOnly(True);self.sync_report.setObjectName('syncReport');layout.addWidget(self.sync_report,1)
    def _build_performance(self):
        layout=self._tab('Rendimento');row=QHBoxLayout()
        self.performance_combo=QComboBox();self.performance_combo.setObjectName('performancePlayer')
        self.performance_combo.currentIndexChanged.connect(self.refresh_performance)
        row.addWidget(self.performance_combo,1);row.addWidget(_button('Ricalcola',self.refresh_performance))
        row.addWidget(_button('Verifica su partite successive',self.evaluate_performance,'evaluatePerformance'));layout.addLayout(row)
        self.performance_notice=QLabel();self.performance_notice.setWordWrap(True);layout.addWidget(self.performance_notice)
        self.performance_table=QTableWidget(0,6);self.performance_table.setObjectName('performanceTable')
        self.performance_table.setHorizontalHeaderLabels(['Campione','Ruolo','Indice','Affidabilità','Partite','Ultima partita'])
        self._table_setup(self.performance_table);self.performance_table.itemSelectionChanged.connect(self.show_performance_details)
        self.performance_details=QTextEdit();self.performance_details.setReadOnly(True)
        split=QSplitter(Qt.Orientation.Vertical);split.addWidget(self.performance_table);split.addWidget(self.performance_details);layout.addWidget(split,1)
    def _build_draft(self):
        outer=QVBoxLayout(self.pick_page);outer.setContentsMargins(0,0,0,0)
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body=QWidget();body.setObjectName('pickBody');layout=QVBoxLayout(body);layout.setContentsMargins(24,17,24,18);layout.setSpacing(12);layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        scroll.setWidget(body);outer.addWidget(scroll)
        controls=QHBoxLayout();controls.setSpacing(8)
        self.mode=QComboBox();self.mode.setObjectName('draftMode')
        for text,value in [('La coppia','duo'),('Il mio ADC','adc'),('Il support','support')]:self.mode.addItem(text,value)
        self.mode.setMinimumWidth(128);controls.addWidget(self.mode)
        self.goal=QComboBox();self.goal.setToolTip('Obiettivo strategico della corsia')
        for text,value in [('Bilanciato','balanced'),('Pressione in corsia','lane'),('Corsia stabile','safe'),('Scaling','scale')]:self.goal.addItem(text,value)
        self.adc_player=QComboBox();self.support_player=QComboBox();self.pool_buttons={}
        self.adc_player.setObjectName('draftAdcPlayer');self.support_player.setObjectName('draftSupportPlayer')
        for role,combo in [('adc',self.adc_player),('support',self.support_player)]:
            controls.addWidget(ui_label('ADC' if role=='adc' else 'SUP','small'))
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon);combo.setMinimumContentsLength(8)
            combo.setToolTip('Profilo '+role+' usato per il pool e il rendimento automatico');controls.addWidget(combo,1)
            button=_button('Pool',lambda checked=False,r=role:self.open_draft_pool(r));button.setObjectName('quiet');button.setAccessibleName('Modifica pool '+role);controls.addWidget(button);self.pool_buttons[role]=button
        layout.addLayout(controls)
        self.champ_boxes={};self.draft_portraits={};self.role_labels={};self.ally_names={}
        band=QFrame();band.setObjectName('contextBand');context=QHBoxLayout(band);context.setContentsMargins(0,0,0,0);context.setSpacing(0)
        self.live_enemy_adc=QComboBox();self.live_enemy_support=QComboBox()
        for field in (self.live_enemy_adc,self.live_enemy_support):
            field.addItem('Automatico',None);field.currentIndexChanged.connect(self.live_roles_changed)
        for key,text in [('ally_adc','Il tuo ADC'),('ally_support','Il tuo support'),('enemy_adc','ADC avversario'),('enemy_support','Support avversario')]:
            card=QFrame();card.setObjectName('lastContext' if key=='enemy_support' else 'contextCard');card_layout=QHBoxLayout(card);card_layout.setContentsMargins(11,10,11,10);card_layout.setSpacing(9)
            portrait=Portrait(48);self.draft_portraits[key]=portrait;card_layout.addWidget(portrait)
            fields=QVBoxLayout();fields.setSpacing(3);fields.addWidget(ui_label(text,'eyebrow'))
            # Internal selection state only: never exposed as an editable draft control.
            combo=QComboBox(self);combo.setObjectName(key);combo.hide();self.champ_boxes[key]=combo
            if key.startswith('ally'):
                name=ui_label('—','lockedChampion',True);self.ally_names[key]=name;fields.addWidget(name)
            if key.startswith('enemy'):
                live=self.live_enemy_adc if key=='enemy_adc' else self.live_enemy_support
                live.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon);live.setMinimumContentsLength(6)
                live.setToolTip('Automatico: il ruolo viene stimato a ogni pick. Scegli un campione visibile per correggerlo.')
                live.setObjectName('correctEnemyAdc' if key=='enemy_adc' else 'correctEnemySupport');fields.addWidget(live);live.setEnabled(False)
            badge=ui_label('Da scegliere' if key.startswith('ally') else 'In attesa','roleConfidence',True);self.role_labels[key]=badge;fields.addWidget(badge)
            card_layout.addLayout(fields,1);context.addWidget(card,1)
        layout.addWidget(band)
        # Bans and detailed notices remain internal; the client supplies all picks.
        self.bans=QLineEdit(self);self.bans.setReadOnly(True);self.bans.hide()
        self.draft_notice=ui_label('','small',True);self.draft_notice.setParent(self);self.draft_notice.hide()
        self.cards_container=QWidget();self.cards_layout=QVBoxLayout(self.cards_container);self.cards_layout.setContentsMargins(0,0,0,0);self.cards_layout.setSpacing(9);layout.addWidget(self.cards_container)
        self.empty_state=QFrame();self.empty_state.setObjectName('primaryCard');empty=QVBoxLayout(self.empty_state);empty.setContentsMargins(28,28,28,28);empty.setSpacing(12)
        self.empty_text=ui_label('Apri League of Legends','emptyTitle',True);self.empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter);empty.addWidget(self.empty_text)
        self.empty_state.setMinimumHeight(190);layout.addWidget(self.empty_state)
        self.more_button=_button('Tutte le alternative',self.show_all_results,'allRecommendations');self.more_button.setObjectName('textAction');layout.addWidget(self.more_button,0,Qt.AlignmentFlag.AlignRight);self.more_button.hide()
        layout.addStretch()
        self.results=QTableWidget(0,5);self.results.setObjectName('recommendationTable')
        self.results.setHorizontalHeaderLabels(['ADC','Support','Indice','Strategia','Profilo personale']);self._table_setup(self.results)
        self.results.itemSelectionChanged.connect(self.show_result_details)
        self.result_details=QTextEdit();self.result_details.setReadOnly(True)
        self.include_apc=QCheckBox('Includi carry AP');self.include_apc.setObjectName('includeApc')
        self.personalization=QCheckBox('Usa anche l’indice di rendimento — sperimentale');self.personalization.setObjectName('experimentalPersonalization');self.personalization.setChecked(False)
        self.familiarity_priority=QCheckBox('Priorità ai campioni praticati recentemente');self.familiarity_priority.setObjectName('familiarityPriority');self.familiarity_priority.setChecked(True)
        self.reference_ranking=QCheckBox('Usa modello statistico se validato e confrontabile');self.reference_ranking.setObjectName('referenceRanking')
        self.record_drafts=QCheckBox('Salva snapshot anonimi dei draft per verifica locale');self.record_drafts.setObjectName('recordDrafts')
        for control in (self.familiarity_priority,self.reference_ranking,self.record_drafts):
            control.toggled.connect(self.persist_preferences);control.toggled.connect(self.schedule_calculate)
        self.mode.currentIndexChanged.connect(self.mode_changed)
        for combo in (self.adc_player,self.support_player,self.mode,self.goal):
            combo.currentIndexChanged.connect(self.persist_preferences);combo.currentIndexChanged.connect(self.schedule_calculate);combo.currentIndexChanged.connect(self.update_draft_context)
        self.include_apc.toggled.connect(self.persist_preferences);self.include_apc.toggled.connect(self.schedule_calculate)
        self.personalization.toggled.connect(self.persist_preferences);self.personalization.toggled.connect(self.schedule_calculate)
    def _build_duo(self):
        layout=self._tab('La tua coppia')
        self.duo_notice=QLabel('I profili scelti nella schermata Pick sono usati per analizzare lo storico comune.')
        self.duo_notice.setWordWrap(True);layout.addWidget(self.duo_notice)
        layout.addWidget(_button('Analizza i due profili selezionati',self.refresh_duo,'analyzeDuo'))
        self.duo_table=QTableWidget(0,6);self.duo_table.setObjectName('duoTable')
        self.duo_table.setHorizontalHeaderLabels(['ADC','Support','Partite','Vittorie','Esito osservato','Squadra verificata'])
        self._table_setup(self.duo_table);self.duo_table.itemSelectionChanged.connect(self.show_duo_details)
        self.duo_details=QTextEdit();self.duo_details.setReadOnly(True)
        split=QSplitter(Qt.Orientation.Vertical);split.addWidget(self.duo_table);split.addWidget(self.duo_details);layout.addWidget(split,1)
    def _build_data(self):
        layout=self._tab('App e dati');self.data_info=QLabel();self.data_info.setWordWrap(True);layout.addWidget(self.data_info)
        row=QHBoxLayout();row.addWidget(_button('Esporta backup SQLite',self.export_backup))
        row.addWidget(_button('Esporta rapporto di analisi',self.export_analysis,'exportAnalysis'))
        row.addWidget(_button('Importa partite JSON',self.import_matches));row.addWidget(_button('Importa pool HTML 0.1',self.import_legacy));layout.addLayout(row)
        box=QGroupBox('Collegamento alla champion select — sperimentale');form=QFormLayout(box)
        self.lockfile=QLineEdit();self.lockfile.setObjectName('lcuLockfile')
        self.ca_file=QLineEdit();self.ca_file.setObjectName('lcuCaFile')
        self.ca_file.setText(str(Path(__file__).resolve().parent/'data'/'riotgames.pem'))
        for label,field in [('Lockfile del client',self.lockfile),('CA Riot inclusa, modificabile',self.ca_file)]:
            row=QHBoxLayout();row.addWidget(field,1);row.addWidget(_button('Scegli…',lambda checked=False,target=field:self.pick_file(target)));form.addRow(label,row)
        self.lcu_button=_button('Leggi stato del client',self.read_lcu,'readLcu');form.addRow(self.lcu_button)
        self.live_notice=QLabel('In attesa del client');self.live_notice.setWordWrap(True);form.addRow(self.live_notice)
        self.lockfile.textChanged.connect(self.invalidate_lcu);self.ca_file.textChanged.connect(self.invalidate_lcu)
        self.lockfile.editingFinished.connect(self.save_connection_fields);self.ca_file.editingFinished.connect(self.save_connection_fields)
        box.setToolTip('Collegamento automatico in sola lettura. Il percorso viene ricordato; le credenziali temporanee non vengono salvate.');layout.addWidget(box)
        options=QGroupBox('Preferenze del consiglio');option_layout=QVBoxLayout(options);self.overview_enabled=QCheckBox('Mostra panoramica a fianco di League in champion select');self.overview_enabled.setObjectName('overviewEnabled');self.overview_enabled.setChecked(True);self.overview_enabled.toggled.connect(self.overview_preference_changed);option_layout.addWidget(self.overview_enabled);option_layout.addWidget(_button('Anteprima panoramica',self.preview_overview,'previewOverview'));goal_row=QFormLayout();goal_row.addRow('Obiettivo corsia',self.goal);option_layout.addLayout(goal_row);option_layout.addWidget(self.include_apc);option_layout.addWidget(self.familiarity_priority);option_layout.addWidget(self.personalization);option_layout.addWidget(self.reference_ranking);option_layout.addWidget(self.record_drafts);layout.addWidget(options)
        reference_box=QGroupBox('Dati matchup · archivio e verifica');reference_layout=QVBoxLayout(reference_box)
        context=QHBoxLayout();context.addWidget(QLabel('Patch dei dati (non rilevata dal client)'));self.reference_patch=QLineEdit('16.24');self.reference_patch.setMaximumWidth(95);self.reference_patch.setToolTip('Patch esatta da consultare; aggiorna quando cambia la patch.');context.addWidget(self.reference_patch);context.addStretch();reference_layout.addLayout(context)
        self.reference_patch.editingFinished.connect(self.persist_preferences);self.reference_patch.editingFinished.connect(self.schedule_calculate)
        reference_box.setToolTip('Le sincronizzazioni alimentano il campione personale. Il riferimento richiede dati Match-V5 indipendenti e autorizzati. Rango storico sconosciuto; coorti separate.')
        commands=QHBoxLayout();commands.addWidget(_button('Copertura dati',self.show_matchup_status));commands.addWidget(_button('Usa contesti già presenti',self.collect_existing_context));reference_layout.addLayout(commands)
        commands=QHBoxLayout();commands.addWidget(_button('Importa riferimento JSON',self.import_reference));commands.addWidget(_button('Valida modello',self.validate_reference));reference_layout.addLayout(commands)
        self.collect_button=_button('Raccogli riferimento Riot (sperimentale)',self.start_reference_collection);self.cancel_collect_button=_button('Interrompi raccolta',self.cancel_reference_collection);self.cancel_collect_button.setEnabled(False);self._reference_worker=None
        commands=QHBoxLayout();commands.addWidget(self.collect_button);commands.addWidget(self.cancel_collect_button);reference_layout.addLayout(commands);layout.addWidget(reference_box)
        diagnostics=QTabWidget();diagnostics.addTab(self.results,'Tutte le alternative');diagnostics.addTab(self.result_details,'Dettaglio del pick')
        self.tools_output=QTextEdit();self.tools_output.setReadOnly(True);diagnostics.addTab(self.tools_output,'Operazioni')
        self.client_output=QTextEdit();self.client_output.setReadOnly(True);diagnostics.addTab(self.client_output,'Diagnostica client');layout.addWidget(diagnostics,1)
        legal=QLabel("BotLane IQ isn't endorsed by Riot Games and doesn't reflect the views or opinions of Riot Games or anyone officially involved in producing or managing Riot Games properties. Riot Games and associated properties are trademarks or registered trademarks of Riot Games, Inc.")
        legal.setWordWrap(True);layout.addWidget(legal)
    @staticmethod
    def _table_setup(table):
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    def fail(self,message):
        self.last_error=str(message);self.statusBar().showMessage(self.last_error)
        if self.dialogs:QMessageBox.warning(self,'Operazione non completata',self.last_error)
    def refresh_state(self,initial=False,selected_player=None):
        self._lcu_signature=None
        try:
            self._loading=True;self.state=self.service.state();prefs=self.state['preferences']
            self.champions={c['id']:c for c in self.state['catalogue']}
            self.official={c['id']:c for c in self.state.get('official_catalogue',self.state['catalogue'])}
            for combo,empty in ((self.account_combo,'Nuovo profilo…'),(self.performance_combo,None),(self.adc_player,'Nessun profilo personale'),(self.support_player,'Nessun profilo personale')):
                previous=combo.currentData();combo.clear()
                if empty is not None:combo.addItem(empty,None)
                for p in self.state['players']:
                    title=p['display_name'] if combo in (self.adc_player,self.support_player) else p['display_name']+' · '+p['game_name']+'#'+p['tag_line']
                    combo.addItem(title,p['id']);combo.setItemData(combo.count()-1,p['game_name']+'#'+p['tag_line'],Qt.ItemDataRole.ToolTipRole)
                _select(combo,selected_player if combo is self.account_combo and selected_player else previous)
            if initial:
                players=self.state['players']
                if players:
                    preferred=prefs.get('adc_player') or players[0]['id']
                    _select(self.account_combo,preferred);_select(self.performance_combo,preferred)
                _select(self.adc_player,prefs.get('adc_player',players[0]['id'] if players else None))
                _select(self.support_player,prefs.get('support_player',players[1]['id'] if len(players)>1 else None))
                _select(self.mode,prefs.get('mode','duo'));_select(self.goal,prefs.get('goal','balanced'))
                self.include_apc.setChecked(bool(prefs.get('include_apc',False)))
                self.personalization.setChecked(bool(prefs.get('personalization',False)))
                self.familiarity_priority.setChecked(bool(prefs.get('familiarity_priority',True)))
                self.reference_ranking.setChecked(bool(prefs.get('reference_ranking',False)))
                self.record_drafts.setChecked(bool(prefs.get('record_drafts',False)))
                self.overview_enabled.setChecked(bool(prefs.get('overview_enabled',True)))
                self.reference_patch.setText(str(prefs.get('reference_patch','16.24')))
            for key,combo in self.champ_boxes.items():
                previous=combo.currentData();combo.clear();combo.addItem('Non noto',None)
                catalogue=self.official.values() if key.startswith('enemy') else self.champions.values()
                for c in sorted(catalogue,key=lambda x:x['name']):
                    if key=='ally_adc' and not any(r in c['roles'] for r in ('adc','apc')):continue
                    if key=='ally_support' and 'support' not in c['roles']:continue
                    combo.addItem(c['name'],c['id'])
                _select(combo,previous)
            k=self.state['knowledge']
            self.data_info.setText('Dati locali: '+self.state['data_dir']+'\nCatalogo strategico '+str(k['version'])+' · '+str(k['synergies'])+' sinergie · '+str(k['counters'])+' controinterazioni. Regole euristiche non validate sulla patch.')
            if self.state.get('migration_backup'):
                self.data_info.setText(self.data_info.text()+'\nCopia automatica prima dell’aggiornamento: '+str(self.state['migration_backup']))
        except Exception as exc:self.fail(str(exc))
        finally:self._loading=False
        self.load_account();self.mode_changed();self.refresh_performance();self.update_draft_context()
    def selected_player(self):
        pid=self.account_combo.currentData()
        if not pid:raise ValueError('Seleziona o salva prima un profilo.')
        return pid
    def load_account(self,*args):
        if self._loading:return
        pid=self.account_combo.currentData();player=next((p for p in self.state['players'] if p['id']==pid),None)
        self.display_name.setText(player['display_name'] if player else '')
        self.riot_id.setText(player['game_name']+'#'+player['tag_line'] if player else '')
        _select(self.platform,player['platform'] if player else 'EUW1')
        cursor=player.get('sync_cursor',{}) if player else {}
        position=cursor.get('next_start',0) if isinstance(cursor,dict) else 0
        self.offset.setValue(position if type(position) is int and position>=0 else 0)
        self.show_sync_position()
        if not player:self.account_info.setText('Nuovo profilo. Il tag del Riot ID non certifica il server.');return
        c=player['coverage'];identity='Identità Riot verificata' if player.get('puuid') else 'Identità Riot ancora da verificare'
        self.account_info.setText(identity+' · '+str(c.get('total_matches',0))+' partite archiviate · '+str(c.get('timeline_15_matches',0))+' con metriche al minuto 15\nPeriodo: '+_date(c.get('first_start_ms'))+' — '+_date(c.get('last_end_ms')))
    def save_account(self):
        self.last_error=None
        try:
            value=self.riot_id.text().strip()
            if '#' not in value:raise ValueError('Inserisci il Riot ID completo, per esempio Nome#TAG.')
            name,tag=value.rsplit('#',1)
            payload={'display_name':self.display_name.text().strip() or name.strip(),'game_name':name.strip(),'tag_line':tag.strip(),'platform':self.platform.currentData()}
            if self.account_combo.currentData():payload['id']=self.account_combo.currentData()
            player=self.service.save_player(payload);self.refresh_state(selected_player=player['id']);self.statusBar().showMessage('Profilo salvato.')
        except Exception as exc:self.fail(str(exc))
    def open_pool(self,role):
        try:
            dialog=PoolDialog(self.service,self.selected_player(),role,self)
            if dialog.exec()==QDialog.DialogCode.Accepted:self.refresh_state()
        except Exception as exc:self.fail(str(exc))
    def open_developer_portal(self):
        if not QDesktopServices.openUrl(QUrl('https://developer.riotgames.com/')):
            self.fail('Impossibile aprire il browser. Visita https://developer.riotgames.com/ per ottenere la chiave.')
    def reset_sync_position(self):
        self.offset.setValue(0);self.show_sync_position()
    def show_sync_position(self,*args):
        if self.offset.value()==0:
            self.sync_cursor_info.setText('Il prossimo lotto partirà dalle partite più recenti. I dati già archiviati restano salvati.')
        else:
            self.sync_cursor_info.setText('Il prossimo lotto riprenderà lo storico dalla posizione '+str(self.offset.value())+'. Per cercare nuove partite, usa «Riparti dalle recenti».')
    def start_sync(self):
        self.last_error=None
        key=self.api_key.text().strip()
        try:
            self._job_id=self.service.start_sync(self.selected_player(),key,self.batch.value(),self.offset.value(),self.with_timelines.isChecked())
            self.sync_button.setEnabled(False);self.cancel_button.setEnabled(True);self.sync_report.clear()
            self.sync_status.setText('Sincronizzazione in corso…');self.timer.start()
        except Exception as exc:self.fail(str(exc).replace(key,'[chiave rimossa]') if key else str(exc))
        finally:self.api_key.clear();key=''
    def poll_sync(self):
        if not self._job_id:return
        try:
            job=self.service.job(self._job_id);progress=job.get('progress')
            text=progress.get('message','Sincronizzazione…') if isinstance(progress,dict) else str(progress or job['status'])
            if isinstance(progress,dict) and progress.get('scanned') is not None:text+=' ('+str(progress['scanned'])+'/'+str(progress.get('limit','?'))+')'
            self.sync_status.setText(text)
            if job['status'] in ('running','cancelling'):return
            self.timer.stop();self.sync_button.setEnabled(True);self.cancel_button.setEnabled(False)
            result=job.get('result')
            self.sync_report.setPlainText(_safe_json(result or {'status':job['status'],'error':job.get('error')}))
            status=result.get('status') if isinstance(result,dict) else job['status']
            self.sync_status.setText('Esito: '+str(status)+'. Consulta copertura e dettagli qui sotto.')
            self._job_id=None;self.refresh_state()
        except Exception as exc:
            self.timer.stop();self._job_id=None;self.sync_button.setEnabled(True);self.cancel_button.setEnabled(False);self.fail(str(exc))
    def cancel_sync(self):
        if self._job_id:self.service.cancel_sync(self._job_id);self.sync_status.setText('Interruzione richiesta; i dati già importati restano salvati.')
    def refresh_performance(self,*args):
        if self._loading:return
        self._evaluation_generation+=1
        pid=self.performance_combo.currentData()
        self.performance_table.setRowCount(0);self.performance_details.clear();self._performance_rows=[]
        if not pid:return
        try:
            data=self.service.performance(pid);self._performance_rows=data['profiles']
            self.performance_notice.setText(data.get('notice','Indice personale sperimentale, non elo né probabilità di vittoria.')+('\nNessuna partita utilizzabile: sincronizza la cronologia per generare il profilo.' if not self._performance_rows else ''))
            self.performance_table.setRowCount(len(self._performance_rows))
            for row,p in enumerate(self._performance_rows):
                values=[self.official.get(p['champion'],{}).get('name',p['champion']),p['role'],'Non stimabile' if p.get('score') is None else str(p['score']),
                        {'LOW':'Bassa','MEDIUM':'Media','HIGH':'Alta'}.get(p.get('confidence'),p.get('confidence','—')),str(p.get('matches',0)),_date(p.get('last_played_ms'))]
                for col,value in enumerate(values):self.performance_table.setItem(row,col,QTableWidgetItem(str(value)))
            if self._performance_rows:self.performance_table.selectRow(0)
        except Exception as exc:self.fail(str(exc))
    def show_performance_details(self):
        row=self.performance_table.currentRow()
        if not 0<=row<len(self._performance_rows):return
        p=self._performance_rows[row]
        lines=[self.official.get(p['champion'],{}).get('name',p['champion'])+' · '+p['role'],
               'Indice: '+str(p.get('score') if p.get('score') is not None else 'non stimabile'),
               '50 è il riferimento della tua cronologia nello stesso ruolo, non la media dei giocatori.',
               'Partite: '+str(p.get('matches',0))+' · ultimi 30 giorni: '+str(p.get('recent_matches_30d',0))+
               ' · osservazioni effettive pesate: '+str(p.get('effective_matches',0)),
               'Completezza dei segnali: '+format(100*p.get('coverage',0),'.0f')+'%','',
               'PERCHÉ QUESTA AFFIDABILITÀ']
        familiar=p.get('familiarity')
        if familiar:lines.insert(2,'Familiarità: '+str(familiar['recent90'])+' partite negli ultimi 90 giorni, '+str(familiar['recent180'])+' negli ultimi 180; '+{'practiced':'praticato','historical':'storico','limited':'poco documentato'}.get(familiar['status'],familiar['status'])+'.')
        lines.extend(p.get('reliability',{}).get('reasons',[]))
        for component in p.get('components',[]):
            if isinstance(component,dict):
                lines.append(str(component.get('name',''))+': indice '+str(component.get('score','—'))+
                             ' · contributo al totale '+str(component.get('contribution_points','—'))+
                             ' · copertura '+format(component.get('coverage',0)*100,'.0f')+'%')
        lines.extend(['','LIMITI']);lines.extend(p.get('warnings',[]))
        lines.extend(['','DETTAGLIO DEI CALCOLI',_safe_json(p)])
        self.performance_details.setPlainText('\n'.join(str(line) for line in lines))
    def evaluate_performance(self):
        pid=self.performance_combo.currentData()
        if not pid:self.fail('Seleziona un profilo.');return
        self._evaluation_generation+=1;generation=self._evaluation_generation
        label=self.performance_combo.currentText()
        def display(result):
            if self._closing or self.performance_combo.currentData()!=pid or generation!=self._evaluation_generation:return
            methods=result.get('methods',{})
            lines=['VERIFICA CRONOLOGICA · '+label,result.get('notice',''),
                   'Partite precedenti: '+str(result.get('training_matches',0))+
                   ' · successive: '+str(result.get('holdout_matches',0))+
                   ' · confrontabili: '+str(result.get('evaluated_matches',0)),
                   'Errore medio dell’indice: più basso significa maggiore stabilità sulle partite successive. Non è un errore sul win rate.']
            for key,method_label in (('personal_model','Modello personale'),('neutral_50','Riferimento neutro 50'),('champion_historical_mean','Media storica del campione')):
                if key in methods:lines.append(method_label+': '+str(methods[key].get('mae_points')))
            if result.get('reason'):lines.append(result['reason'])
            lines.extend(['',_safe_json(result)]);self.performance_details.setPlainText('\n'.join(lines))
        self._launch_task(lambda:self.service.evaluate_player(pid),display)
    def refresh_duo(self):
        self.duo_table.setRowCount(0);self.duo_details.clear();self._duo_rows=[]
        try:
            data=self.service.duo_analysis(self.adc_player.currentData(),self.support_player.currentData())
            self.duo_notice.setText(data.get('notice','Storico condiviso descrittivo, senza bonus automatici.')+
                                   '\n'+data['players']['adc']+' ADC · '+data['players']['support']+' support')
            for key,verified in (('verified_pairs',True),('unverified_pairs',False)):
                for pair in data.get(key,[]):self._duo_rows.append({**pair,'verified':verified})
            self.duo_table.setRowCount(len(self._duo_rows))
            for row,p in enumerate(self._duo_rows):
                rate=p.get('win_rate');percent='—' if rate is None else format(rate*100,'.1f')+'%'
                values=[self.champions.get(p.get('adc'),{}).get('name',p.get('adc','—')),
                        self.champions.get(p.get('support'),{}).get('name',p.get('support','—')),
                        str(p.get('matches',0)),str(p.get('wins','—')),percent,'Sì' if p['verified'] else 'No · contesto storico assente']
                for col,value in enumerate(values):self.duo_table.setItem(row,col,QTableWidgetItem(value))
            self.duo_details.setPlainText(_safe_json(data))
        except Exception as exc:self.fail(str(exc))
    def show_duo_details(self):
        row=self.duo_table.currentRow()
        if 0<=row<len(self._duo_rows):
            self.duo_details.setPlainText('Esiti osservati su queste partite, non probabilità della prossima partita. La compresenza non dimostra un premade.\n\n'+_safe_json(self._duo_rows[row]))
    def persist_preferences(self,*args):
        if self._loading:return
        try:self.service.save_preferences({'adc_player':self.adc_player.currentData(),'support_player':self.support_player.currentData(),'mode':self.mode.currentData(),'goal':self.goal.currentData(),'include_apc':self.include_apc.isChecked(),'personalization':self.personalization.isChecked(),'familiarity_priority':self.familiarity_priority.isChecked(),'reference_ranking':self.reference_ranking.isChecked(),'reference_patch':self.reference_patch.text().strip(),'record_drafts':self.record_drafts.isChecked(),'overview_enabled':self.overview_enabled.isChecked()})
        except Exception as exc:self.fail(str(exc))
    def mode_changed(self,*args):
        self.champ_boxes['ally_adc'].setEnabled(self.mode.currentData()!='adc');self.champ_boxes['ally_support'].setEnabled(self.mode.currentData()!='support')
        self.update_draft_context()
    def _champ_value(self,combo):
        text=combo.currentText().strip()
        if not text or text=='Non noto':return None
        index=combo.findText(text,Qt.MatchFlag.MatchFixedString)
        if index<0:raise ValueError('Campione non riconosciuto: '+text)
        return combo.itemData(index)
    def calculate(self):
        self.last_error=None
        self._recommendation_rows=[];self.results.setRowCount(0);self.result_details.clear();self.draft_notice.clear();self.render_recommendations()
        if not self._lcu_managed or not self._lcu_snapshot or self._lcu_snapshot.get('phase')!='ChampSelect':return
        if time.monotonic()-self._lcu_snapshot_at>15:self.invalidate_lcu();return
        role=self.mode.currentData()
        if self._lcu_managed and self._live_missing_allies:
            self.draft_notice.setText('Scheda strategica non disponibile: '+', '.join(self._live_missing_allies))
            self.render_recommendations();return
        if self._lcu_managed and role in ('adc','support') and self.champ_boxes['ally_'+role].currentData():
            self.draft_notice.setText(('ADC' if role=='adc' else 'Support')+' già confermato')
            self.render_recommendations();return
        try:
            draft={'mode':self.mode.currentData(),'goal':self.goal.currentData(),'include_apc':self.include_apc.isChecked()}
            for key,combo in self.champ_boxes.items():draft[key]=self._champ_value(combo) if combo.isEnabled() else None
            aliases={c['id'].casefold():c['id'] for c in self.official.values()};aliases.update({c['name'].casefold():c['id'] for c in self.official.values()})
            bans=[]
            for name in self.bans.text().split(','):
                name=name.strip()
                if not name:continue
                if name.casefold() not in aliases:raise ValueError('Campione bannato non riconosciuto: '+name)
                bans.append(aliases[name.casefold()])
            draft['bans']=bans
            draft['taken']=self._live_taken if self._lcu_managed else []
            apply_personal=self.personalization.isChecked() and (not self._lcu_managed or self._live_queue==420)
            result=self.service.recommend(draft,self.adc_player.currentData(),self.support_player.currentData(),personalization=apply_personal,limit=1000,queue=self._live_queue if self._lcu_managed else 420)
            if self._lcu_managed and self._live_queue in (400, 440):
                result['notice']+=' Sessione Normal Draft/Flex: rendimento e modello ranked non modificano l’ordine; la familiarità resta una preferenza.'
            if self._lcu_managed:
                try:self.service.record_draft(result,self._live_queue,self._role_inference)
                except OSError:self.statusBar().showMessage('Snapshot di verifica non salvato.')
            self._recommendation_rows=result['results'];self.results.setRowCount(len(self._recommendation_rows));self.result_details.clear()
            self.draft_notice.setText(result['notice']+' · Candidati valutati: '+str(result['evaluated']))
            for row,item in enumerate(self._recommendation_rows):
                summary=[role+': '+('n.d.' if not profile or profile.get('score') is None else str(profile['score'])) for role,profile in item.get('personal_profiles',{}).items()]
                values=[self.champions.get(item.get('adc'),{}).get('name','Non noto'),self.champions.get(item.get('support'),{}).get('name','Non noto'),str(item['score']),str(item.get('strategic_score',item['score'])),' · '.join(summary)]
                for col,value in enumerate(values):self.results.setItem(row,col,QTableWidgetItem(value))
            if self._recommendation_rows:self.results.selectRow(0)
            self.render_recommendations();self.update_draft_context();self.persist_preferences()
        except Exception as exc:
            self.draft_notice.setText(str(exc));self.render_recommendations();self.fail(str(exc))
    def show_result_details(self):
        row=self.results.currentRow()
        if not 0<=row<len(self._recommendation_rows):return
        item=self._recommendation_rows[row]
        self.result_details.setPlainText(self._result_detail_text(item,self._recommendation_rows[0] if row>0 else None))
    def _result_detail_text(self,item,top=None):
        lines=['COME LEGGERE IL CONSIGLIO',
               'Compatibilità '+format(float(item['score']),'.1f')+'/100 · indice euristico: non è una probabilità di vittoria.',
               'Il punteggio confronta i candidati di questo draft. Regole dei kit e rendimento personale hanno limiti diversi.','','VANTAGGI, CONTRIBUTI E CONDIZIONI']
        for term in item.get('terms',[]):
            points=float(term.get('points',0))
            if abs(points)<0.005:continue
            lines.append(str(term.get('label',''))+'  '+format(points,'+.2f')+' pt')
            if term.get('detail'):lines.append(term['detail'])
            lines.append('')
        lines.append('PIANO DI CORSIA E CONDIZIONI')
        evidence=item.get('rule_evidence',[])
        if not evidence:lines.append('Nessuna interazione specifica revisionata per questa scelta. Il consiglio usa i profili generali dei campioni.')
        for rule in evidence:
            lines.append(rule.get('text',''))
            if rule.get('conditions'):lines.append('Quando: '+'; '.join(rule['conditions']))
            if rule.get('caution'):lines.append('Attenzione: '+rule['caution'])
            lines.append('')
        difficulty=item.get('difficulty',{})
        lines.extend(['','DIFFICOLTÀ DI ESECUZIONE'])
        for role,data in difficulty.get('champions',{}).items():
            if not data:continue
            name=self.official.get(data.get('champion'),{}).get('name',data.get('champion',role))
            lines.append(str(name)+' · meccanica '+str(data.get('mechanical','—'))+'/5 · decisioni '+str(data.get('decision','—'))+'/5')
            lines.extend(data.get('notes',[]))
        coordination=difficulty.get('coordination',{})
        if coordination.get('level') is not None:lines.append('Coordinazione della coppia: '+str(coordination['level'])+'/5. Valutazione editoriale delle richieste, non della tua bravura.')
        lines.extend(['','IL VOSTRO RENDIMENTO'])
        for role,profile in item.get('personal_profiles',{}).items():
            title='ADC' if role=='adc' else 'Support'
            if not profile:lines.append(title+': storico insufficiente.');continue
            confidence={'LOW':'bassa','MEDIUM':'media','HIGH':'alta'}.get(profile.get('confidence'),'non stimabile')
            score=str(profile.get('score')) if profile.get('score') is not None else 'non stimabile'
            lines.append(title+': indice '+score+' · '+str(profile.get('matches',0))+' partite · affidabilità '+confidence+'.')
            lines.extend(profile.get('reliability',{}).get('reasons',[]))
        lines.append('Contributo del rendimento (sperimentale): '+format(float(item.get('personal_adjustment',0)),'+.2f')+' pt.')
        lines.extend(['','PRIORITÀ DI SCELTA · '+item.get('selection_policy',{}).get('label','Matchup libero')])
        for role,info in item.get('familiarity',{}).items():
            if info:lines.append(role+': '+str(info['matches'])+' partite totali · '+str(info['recent90'])+' negli ultimi 90 giorni · ultima partita '+str(info['last_days'])+' giorni fa.')
            else:lines.append(role+': familiarità non documentata.')
        policy=item.get('selection_policy',{});lines.append(policy.get('notice',''))
        if policy.get('active') and not policy.get('within_band',True):lines.append('Fuori dalla fascia comfort: '+str(policy.get('gap_to_best'))+' punti sotto la migliore strategia.')
        if policy.get('lower_priority_roles'):lines.append('Priorità inferiore per: '+', '.join(policy['lower_priority_roles'])+'. Disattiva la priorità comfort in Impostazioni per confrontare soltanto la strategia.')
        if top is not None:
            lines.append('Rispetto alla prima scelta: strategia '+format(item.get('strategic_score',item['score'])-top.get('strategic_score',top['score']),'+.2f')+' pt; ruoli praticati '+str(policy.get('practiced_roles',0))+' contro '+str(top.get('selection_policy',{}).get('practiced_roles',0))+'.')
            groups=('matchup','synergy','lane','mechanics','goal','personal')
            for group in groups:
                diff=sum(t['points'] for t in item['terms'] if t['group']==group)-sum(t['points'] for t in top['terms'] if t['group']==group)
                if abs(diff)>.01:lines.append({'matchup':'Matchup','synergy':'Sinergia','lane':'Wave','mechanics':'Interazioni','goal':'Obiettivo','personal':'Rendimento'}[group]+': '+format(diff,'+.2f')+' pt rispetto alla prima.')
        lines.extend(['','STATISTICHE OSSERVATE · non aggiustate'])
        for source,stats in item.get('observed_matchups',{}).items():
            context=stats['context'];lines.append(('Storico locale' if source=='personal' else 'Riferimento importato')+' · '+context['platform']+' · patch '+context['patch']+' · '+str(context['matches'])+' partite nel campione · rango sconosciuto.')
            labels={'exact':'Coppia contro coppia','pair':'Coppia alleata','adc_vs_adc':'ADC contro ADC','support_vs_support':'Support contro support','adc_vs_support':'ADC contro support','support_vs_adc':'Support contro ADC'}
            for kind,stat in stats['stats'].items():
                if stat:lines.append(labels[kind]+': '+str(stat['wins'])+'/'+str(stat['n'])+' vittorie ('+format(100*stat['rate'],'.1f')+'%), Wilson 95% '+format(100*stat['wilson95'][0],'.1f')+'–'+format(100*stat['wilson95'][1],'.1f')+'%.')
            if not any(stats['stats'].values()):lines.append('Nessuna osservazione pertinente disponibile.')
        if item.get('reference_ranking_applied'):lines.append('L’ordine usa il contrasto del modello statistico validato nello stesso campione, non i punti editoriali.')
        else:lines.append('Nessun modello statistico applicato all’ordine.')
        coverage=item.get('knowledge_coverage',{})
        lines.extend(['','COPERTURA DEL MATCHUP',
            'Profili dei campioni: '+str(coverage.get('champion_profiles_available',0))+'/'+str(coverage.get('champions_selected',0))+'.',
            'Interazioni specifiche contro gli avversari: '+str(coverage.get('reviewed_counter_pairs',0))+'/'+str(coverage.get('total_counter_pairs',0))+'.',
            'Sinergia specifica: '+('presente' if coverage.get('specific_synergy')=='reviewed' else 'non revisionata')+'.',
            coverage.get('notice','')])
        for pair in coverage.get('counter_pairs',[]):
            if not pair.get('strategic_profile_available'):lines.append('Profilo strategico mancante: '+str(pair.get('enemy','campione sconosciuto'))+'.')
        lines.extend(['','LIMITI E RISCHI']);lines.extend(item.get('warnings',[]))
        lines.append('I ruoli avversari automatici sono stime dai pick visibili. Una correzione manuale può cambiare il consiglio.')
        sources=[]
        for rule in evidence:
            for source in rule.get('sources',[]):
                if source not in sources:sources.append(source)
        if sources:lines.extend(['','FONTI DELLE INTERAZIONI',*sources])
        return '\n'.join(str(line) for line in lines)


    def export_backup(self):
        path,_=QFileDialog.getSaveFileName(self,'Esporta backup','BotLaneIQ-backup.sqlite','Database SQLite (*.sqlite)')
        if not path:return
        try:self.service.backup(path);self.tools_output.setPlainText('Backup salvato: '+path)
        except Exception as exc:self.fail(str(exc))
    def export_analysis(self):
        path,_=QFileDialog.getSaveFileName(self,'Esporta analisi aggregata','BotLaneIQ-analisi.json','JSON (*.json)')
        if path:self._launch_task(lambda:{'rapporto_salvato':self.service.export_analysis(path)},self._data_result)
    def import_matches(self):
        try:pid=self.selected_player()
        except Exception as exc:self.fail(str(exc));return
        paths,_=QFileDialog.getOpenFileNames(self,'Seleziona dettagli Match-V5',filter='JSON (*.json)')
        if not paths:return
        timelines,_=QFileDialog.getOpenFileNames(self,'Timeline facoltative: selezionale oppure premi Annulla',filter='JSON (*.json)')
        self._launch_task(lambda:self.service.import_files(pid,paths,timelines),self._data_result)
    def show_matchup_status(self):
        self._launch_task(self.service.matchup_status,self._data_result)
    def collect_existing_context(self):
        self._launch_task(self.service.collect_existing_context,self._data_result)
    def import_reference(self):
        paths,_=QFileDialog.getOpenFileNames(self,'Seleziona dettagli Match-V5 indipendenti e autorizzati',filter='JSON (*.json)')
        if paths:self._launch_task(lambda:self.service.import_reference(paths),self._data_result)
    def start_reference_collection(self):
        if self._reference_worker is not None:return
        dialog=QDialog(self);dialog.setWindowTitle('Raccolta di riferimento Riot');layout=QVBoxLayout(dialog)
        note=QLabel('Uso privato autorizzato tramite API ufficiale. Una pagina della classifica ranked, 30 giocatori al massimo, fino a 600 partite recenti. Non è un campione casuale del meta. La raccolta può richiedere molte richieste: puoi interromperla. Nessuna identità viene conservata.');note.setWordWrap(True);layout.addWidget(note)
        form=QFormLayout();platform=QComboBox();[platform.addItem(p,p) for p in PLATFORM_REGIONS];_select(platform,self.platform.currentData() or 'EUW1')
        tier=QComboBox();tier.addItems(['IRON','BRONZE','SILVER','GOLD','PLATINUM','EMERALD','DIAMOND']);tier.setCurrentText('GOLD');division=QComboBox();division.addItems(['I','II','III','IV'])
        page=QSpinBox();page.setRange(1,1000);offset=QSpinBox();offset.setRange(0,10000);cap=QSpinBox();cap.setRange(20,600);cap.setValue(100)
        key=QLineEdit();key.setEchoMode(QLineEdit.EchoMode.Password);key.setPlaceholderText('Chiave Riot locale, non salvata')
        for label,field in [('Server',platform),('Fascia al campionamento',tier),('Divisione',division),('Pagina',page),('Offset giocatori',offset),('Massimo partite nel lotto',cap),('Chiave API',key)]:form.addRow(label,field)
        layout.addLayout(form);consent=QCheckBox('Confermo l’uso privato autorizzato e il rispetto delle condizioni Riot.');layout.addWidget(consent)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel);buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False);consent.toggled.connect(buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled);buttons.accepted.connect(dialog.accept);buttons.rejected.connect(dialog.reject);layout.addWidget(buttons)
        if not dialog.exec():key.clear();return
        token=key.text().strip();key.clear()
        if not token:self.fail('Inserisci la chiave API solo nell’app.');return
        params=(platform.currentData(),tier.currentText(),division.currentText(),page.value(),offset.value(),cap.value())
        from botlane.reference_collect import collect_ladder
        from botlane.riot_client import RiotClient
        def work():
            p,t,d,n,o,c=params;cancel=lambda:QThread.currentThread().isInterruptionRequested()
            return collect_ladder(self.service,RiotClient(token,cancel=cancel),p,t,d,n,offset=o,max_matches=c,cancel=cancel)
        self.collect_button.setEnabled(False);self.cancel_collect_button.setEnabled(True)
        def finish():
            self._reference_worker=None;self.collect_button.setEnabled(True);self.cancel_collect_button.setEnabled(False)
        self._reference_worker=self._launch_task(work,self._data_result,on_finished=finish)
    def cancel_reference_collection(self):
        if self._reference_worker is not None:self._reference_worker.requestInterruption();self.statusBar().showMessage('Interruzione raccolta: le partite già salvate restano nell’archivio.')
    def validate_reference(self):
        platform=self.platform.currentData() or 'EUW1';patch=self.reference_patch.text().strip()
        self._launch_task(lambda:self.service.train_reference(platform,patch),self._data_result)
    def import_legacy(self):
        try:pid=self.selected_player()
        except Exception as exc:self.fail(str(exc));return
        path,_=QFileDialog.getOpenFileName(self,'Importa pool HTML 0.1',filter='JSON (*.json)')
        if not path:return
        try:
            p=Path(path)
            if p.stat().st_size>1_000_000:raise ValueError('File profilo troppo grande.')
            result=self.service.import_legacy_pool(pid,json.loads(p.read_text(encoding='utf-8-sig')));self._data_result(result)
        except Exception as exc:self.fail(str(exc))
    def pick_file(self,target):
        path,_=QFileDialog.getOpenFileName(self,'Seleziona file')
        if path:target.setText(path);self.save_connection_fields()
    def _launch_task(self,function,callback,on_error=None,on_finished=None):
        worker=TaskWorker(function,self);self._workers.add(worker);worker.succeeded.connect(callback);worker.failed.connect(on_error or self.fail)
        worker.finished.connect(lambda:self._worker_done(worker))
        if on_finished:worker.finished.connect(on_finished)
        worker.start()
        if not self._lcu_busy:self.statusBar().showMessage('Operazione in corso…')
        return worker
    def _worker_done(self,worker):
        self._workers.discard(worker);worker.deleteLater();self.lcu_button.setEnabled(True)
        if self._closing and not self._workers:self.close()
    def _data_result(self,result):
        self.tools_output.setPlainText(_safe_json(result));self.refresh_state()
    def restore_client_settings(self):
        settings=self.service.client_settings()
        self._loading=True
        self.lockfile.setText(settings.get('lockfile_path',''))
        self.ca_file.setText(settings.get('ca_file') or str(Path(__file__).resolve().parent/'data'/'riotgames.pem'))
        self._loading=False
        # Migrate the old manual-mode preference: the desktop always follows LCU.
        if not settings.get('auto_connect',True):
            try:self.service.save_client_settings({'auto_connect':True})
            except Exception as exc:self.fail(str(exc))
        self.update_draft_context();self.render_recommendations();self.lcu_timer.start();QTimer.singleShot(0,self.poll_lcu)

    def save_connection_fields(self):
        if self._loading:return
        try:
            bundled=str(Path(__file__).resolve().parent/'data'/'riotgames.pem')
            ca=self.ca_file.text().strip()
            self.service.save_client_settings({'lockfile_path':self.lockfile.text().strip(),'ca_file':'' if ca==bundled else ca})
            self.statusBar().showMessage('Collegamento salvato. Al prossimo avvio verrà ripristinato.')
        except Exception as exc:self.fail(str(exc))
    def read_lcu(self):
        if self._lcu_busy or self._closing:return
        settings={'lockfile_path':self.lockfile.text().strip(),'ca_file':self.ca_file.text().strip(),'auto_connect':True}
        def work():
            from botlane.client_connection import read_client_snapshot
            return read_client_snapshot(settings,bundled_ca=Path(__file__).resolve().parent/'data'/'riotgames.pem')
        self._lcu_busy=True;self.lcu_button.setEnabled(False);generation=self._lcu_generation
        self._launch_task(work,lambda result:self.receive_lcu(result) if generation==self._lcu_generation and not self._closing else None,
                          lambda error:self.lcu_failed(error) if generation==self._lcu_generation and not self._closing else None,self.lcu_finished)
    def lcu_finished(self):
        self._lcu_busy=False;self.lcu_button.setEnabled(True)


    def invalidate_lcu(self,*args):
        self._lcu_generation+=1;self._lcu_snapshot=None;self._lcu_signature=None
        if self._lcu_managed:self.clear_live_draft()
        self.set_client_status('waiting');self.render_recommendations()

    def poll_lcu(self):
        if self._closing or self._loading:return
        if self._lcu_managed and time.monotonic()-self._lcu_snapshot_at>15:
            self.invalidate_lcu()
        if not self._lcu_busy:self.read_lcu()

    def lcu_failed(self,message):
        self._lcu_snapshot=None
        self.live_notice.setText(message)
        if self._lcu_managed:self.clear_live_draft()
        self.set_client_status('error',message);self.render_recommendations()

    def clear_live_draft(self):
        self._applying_live=True
        for field in self.champ_boxes.values():_select(field,None)
        self.bans.clear();self.results.setRowCount(0);self.result_details.clear();self._recommendation_rows=[]
        self._lcu_signature=None;self._lcu_managed=False;self._live_taken=[];self._live_queue=None;self._live_missing_allies=[];self._role_inference={};self._last_draft_id=None
        self._last_visible_enemies=set();self._unsupported_allies={}
        for field in (self.live_enemy_adc,self.live_enemy_support):
            field.blockSignals(True);field.clear();field.addItem('Automatico',None);field.blockSignals(False)
        self._applying_live=False
        self.draft_notice.clear();self.render_recommendations();self.update_draft_context();self._reset_overview_session()
    def receive_lcu(self,result):
        from botlane.draft_client import visible_draft
        self._lcu_snapshot=result;self._lcu_snapshot_at=time.monotonic();self.client_output.setPlainText(_safe_json(result))
        try:visible=visible_draft(result,list(self.official.values()),auto_roles=True)
        except ValueError as exc:self.lcu_failed(str(exc));return
        if not visible['available']:
            if self._lcu_managed:self.clear_live_draft()
            self._last_draft_id=None
            phase=result.get('phase') if result.get('connected') else 'waiting'
            self.set_client_status('unsupported' if phase=='ChampSelect' else phase or 'connected',visible['notice'])
            self.live_notice.setText(result.get('notice') or visible['notice'])
            self.update_draft_context();self.render_recommendations();return
        draft_id=result.get('draft_id');previous_id=getattr(self,'_last_draft_id',None)
        changed_session=bool(draft_id and previous_id and draft_id!=previous_id)
        if changed_session:self._lcu_signature=None;self._reset_overview_session()
        if draft_id:self._last_draft_id=draft_id
        for field in (self.live_enemy_adc,self.live_enemy_support):
            previous=None if changed_session else field.currentData()
            options=[field.itemData(i) for i in range(1,field.count())]
            # Unchanged polling must not close an open role-selection dropdown.
            if changed_session or options!=visible['enemy_options']:
                field.blockSignals(True);field.clear();field.addItem('Automatico',None)
                for champion in visible['enemy_options']:field.addItem(self.official[champion]['name'],champion)
                _select(field,previous);field.blockSignals(False)
        self._last_visible_enemies=set(visible['enemy_options'])
        self.set_client_status('ChampSelect','Lettura locale · aggiornamento ogni 3 secondi')
        self.live_notice.setText(visible['notice'])
        self.apply_lcu()

    def live_roles_changed(self,*args):
        if self._loading or self._applying_live or not self._lcu_managed:return
        # Selecting a pick already assigned to the other role releases that override.
        source=self.sender()
        if source in (self.live_enemy_adc,self.live_enemy_support):
            other=self.live_enemy_support if source is self.live_enemy_adc else self.live_enemy_adc
            if source.currentData() is not None and source.currentData()==other.currentData():
                other.blockSignals(True);_select(other,None);other.blockSignals(False)
        self._lcu_signature=None
        if self._lcu_snapshot:self.apply_lcu()

    def apply_lcu(self):
        if not self._lcu_snapshot:return
        if time.monotonic()-self._lcu_snapshot_at>15:
            self.invalidate_lcu();self.live_notice.setText('Lettura del client scaduta. Riprovo automaticamente.');return
        from botlane.draft_client import visible_draft
        try:
            visible=visible_draft(self._lcu_snapshot,list(self.official.values()),auto_roles=True,
                                  enemy_adc=self.live_enemy_adc.currentData(),enemy_support=self.live_enemy_support.currentData())
            if not visible['available']:
                self.clear_live_draft();return
            self._role_inference=visible.get('role_inference',{})
            signature=(self.mode.currentData(),self.goal.currentData(),self.adc_player.currentData(),self.support_player.currentData(),
                       self.personalization.isChecked(),self.include_apc.isChecked(),self.familiarity_priority.isChecked(),self.reference_ranking.isChecked(),self.reference_patch.text(),
                       *(visible[k] for k in ('ally_adc','ally_support','enemy_adc','enemy_support')),tuple(visible['bans']),tuple(visible['taken']),visible['queue_id'])
            self._lcu_managed=True;self._live_taken=visible['taken'];self._live_queue=visible['queue_id']
            self.update_draft_context()
            if signature==self._lcu_signature:return
            self._lcu_signature=signature;self._applying_live=True;self._live_missing_allies=[];self._unsupported_allies={}
            for key,field in self.champ_boxes.items():
                champion=visible[key]
                if champion and field.findData(champion)<0:
                    _select(field,None);self._unsupported_allies[key]=champion;self._live_missing_allies.append(self.official.get(champion,{}).get('name',champion));visible['warnings'].append('Scheda strategica alleata mancante per '+champion+'.')
                else:_select(field,champion)
            self.bans.setText(', '.join(visible['bans']));self._applying_live=False;self.update_draft_context()
            self.calculate();self.live_notice.setText(visible['notice']+' '+' '.join(visible['warnings']))
        except ValueError as exc:
            self._applying_live=False;self.results.setRowCount(0);self.result_details.clear();self._recommendation_rows=[];self._lcu_signature=None
            self.live_notice.setText(str(exc));self.draft_notice.setText(str(exc));self.render_recommendations()
    def schedule_calculate(self,*args):
        if self._loading or self._applying_live or not hasattr(self,'draft_timer'):return
        self._lcu_signature=None;self.draft_timer.start()


    def auto_calculate(self):
        if self._closing or self._loading:return
        if self._lcu_snapshot and self._lcu_snapshot.get('phase')=='ChampSelect':self.apply_lcu()

    def update_draft_context(self):
        if not hasattr(self,'champ_boxes') or not hasattr(self,'official'):return
        for key,combo in self.champ_boxes.items():
            champion=self._unsupported_allies.get(key) or combo.currentData();name=self.official.get(champion,{}).get('name',champion or '')
            self.draft_portraits[key].set_champion(champion,name)
            if key.startswith('enemy'):
                live=self.live_enemy_adc if key=='enemy_adc' else self.live_enemy_support
                role=key[6:];meta=self._role_inference.get('assignments',{}).get(role,{})
                live.setEnabled(self._lcu_managed and live.count()>1)
                confidence=meta.get('confidence_label','Da confermare')
                state=meta.get('confidence')
                self.role_labels[key].setText(('Corretto' if state=='manual' else 'Stima '+confidence.lower() if state in ('high','medium') else 'Da confermare') if self._lcu_managed else '')
                self.role_labels[key].setToolTip(meta.get('reason',''))
                inferred=self.official.get(meta.get('champion'),{}).get('name')
                live.setItemText(0,'Auto · '+inferred if inferred else 'Automatico' if self._lcu_managed else '—')
            else:
                self.ally_names[key].setText(name or '—')
                self.role_labels[key].setText('Confermato' if champion else 'Da scegliere' if self._lcu_managed else '')
        for role,combo in (('adc',self.adc_player),('support',self.support_player)):
            player=next((p for p in getattr(self,'state',{}).get('players',[]) if p['id']==combo.currentData()),None)
            pool=player['pools'][role] if player else {'enabled':False,'champions':[]}
            active=pool.get('enabled',False);count=len(pool.get('champions',[]));button=self.pool_buttons[role]
            button.setText('Pool · '+str(count) if active else 'Pool libero')
            button.setToolTip(('Solo '+str(count)+' campioni selezionati.' if active else 'Filtro pool disattivato.')+' Premi per modificare.')

    def render_recommendations(self):
        while self.cards_layout.count():
            child=self.cards_layout.takeAt(0)
            if child.widget():child.widget().deleteLater()
        self._rendered_cards=[];rows=self._recommendation_rows
        self.empty_state.setVisible(not rows);self.more_button.setVisible(len(rows)>3)
        self.draft_notice.hide()
        if not rows:
            state=client_status(self._status_key)
            message=self.draft_notice.text() if self._lcu_managed else state['empty']
            # Keep actionable failures, but don't duplicate a full diagnostic paragraph.
            if self._lcu_managed and not message:message='In attesa dei pick'
            self.empty_text.setToolTip('')
            if self._lcu_managed and 'pool è vuoto' in message:
                self.empty_text.setToolTip(message);message='Il pool è vuoto'
            elif self._lcu_managed and (len(message)>180 or 'Candidati valutati:' in message):
                self.empty_text.setToolTip(message);message='Nessun pick disponibile'
            self.empty_text.setText(message);return
        names={k:v['name'] for k,v in self.official.items()};mode=self.mode.currentData()
        for index,item in enumerate(rows[:3]):
            card=RecommendationCard(item,index,names,mode,primary=index==0);card.clicked.connect(self.open_pick_details);card.setToolTip(self.draft_notice.text());self.cards_layout.addWidget(card);self._rendered_cards.append(card)
        self.more_button.setText('Tutte le alternative ('+str(len(rows))+')  →')

    def open_pick_details(self,index,rows=None):
        rows=self._recommendation_rows if rows is None else rows
        if not 0<=index<len(rows):return
        dialog=QDialog(self);dialog.setWindowTitle('Perché questo pick');dialog.resize(720,650);layout=QVBoxLayout(dialog)
        item=rows[index];names=[self.official.get(item.get(role),{}).get('name') for role in ('adc','support')]
        layout.addWidget(ui_label(' + '.join(n for n in names if n),'championName'))
        text=QTextEdit();text.setReadOnly(True);text.setPlainText(self._result_detail_text(item,rows[0] if index else None));layout.addWidget(text)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Close);buttons.rejected.connect(dialog.reject);layout.addWidget(buttons);dialog.exec()
    def show_all_results(self):
        dialog=QDialog(self);dialog.setWindowTitle('Confronta tutti i candidati');dialog.resize(920,650);layout=QVBoxLayout(dialog)
        layout.addWidget(ui_label('Confronta le alternative','championName'))
        search=QLineEdit();search.setPlaceholderText('Cerca un campione, ad esempio Leona');layout.addWidget(search)
        snapshot=tuple(self._recommendation_rows)
        table=QTableWidget(len(snapshot),6)
        table.setHorizontalHeaderLabels(['Pos.','ADC','Support','Strategia','Priorità','Familiarità 90g']);self._table_setup(table)
        for row,item in enumerate(snapshot):
            personal=' · '.join(r+': '+str((p or {}).get('recent90',0)) for r,p in item.get('familiarity',{}).items())
            values=[str(row+1)]+[self.official.get(item.get(r),{}).get('name','Da scegliere') for r in ('adc','support')]+[str(item.get('strategic_score',item['score'])),item.get('selection_policy',{}).get('label','Matchup libero'),personal or 'Non documentata']
            for col,value in enumerate(values):table.setItem(row,col,QTableWidgetItem(value))
        def filter_rows(text):
            q=text.strip().casefold()
            for row in range(table.rowCount()):table.setRowHidden(row,bool(q and not any(q in table.item(row,c).text().casefold() for c in (1,2))))
        search.textChanged.connect(filter_rows)
        table.cellDoubleClicked.connect(lambda row,col:self.open_pick_details(row,snapshot));layout.addWidget(table)
        table.setToolTip('Snapshot del draft all’apertura. Doppio clic per il confronto dettagliato con il primo pick.')
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Close);buttons.rejected.connect(dialog.reject);layout.addWidget(buttons);dialog.exec()
    def closeEvent(self,event):
        self._closing=True;self._lcu_generation+=1
        self.api_key.clear();self.service.shutdown();self.timer.stop();self.lcu_timer.stop();self.draft_timer.stop();self.overview_timer.stop();self.overview.hide()
        self.overview_motion_timer.stop()
        if self._overview_preview is not None:self._overview_preview.hide()
        if self._workers:
            self._closing=True
            for worker in self._workers:worker.requestInterruption()
            self.statusBar().showMessage("Chiusura dopo il completamento dell'operazione corrente…");event.ignore();return
        event.accept()

def main(argv=None):
    parser=argparse.ArgumentParser(description='BotLane IQ desktop')
    parser.add_argument('--data-dir',type=Path,help='Cartella separata per profili e storico')
    parser.add_argument('--restore',type=Path,help="Ripristina un backup prima di aprire l'app")
    args=parser.parse_args(argv)
    if os.name=='nt':
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('BotLaneIQ.Desktop')
        except (AttributeError,OSError):pass
    app=QApplication.instance() or QApplication(sys.argv[:1])
    app.setOrganizationName('BotLaneIQ');app.setApplicationName('BotLaneIQ');data_dir=args.data_dir or default_data_dir()
    try:
        if args.restore:
            from botlane.backup import restore_backup
            restore_backup(args.restore,data_dir/'profiles.sqlite')
        service=AppService(data_dir);window=Window(service);window.show();return app.exec()
    except Exception as exc:
        try:
            data_dir.mkdir(parents=True,exist_ok=True)
            (data_dir/'startup-error.log').write_text(datetime.now().isoformat()+' · '+type(exc).__name__+' · avvio non riuscito\n',encoding='utf-8')
        except OSError:pass
        QMessageBox.critical(None,'Avvio non riuscito','Impossibile avviare BotLane IQ ('+type(exc).__name__+'). Controlla il percorso dati e le istruzioni incluse.')
        return 2

if __name__=='__main__':sys.exit(main())

