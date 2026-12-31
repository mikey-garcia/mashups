"""Scrollable, zoomable, editable multitrack waveform canvas."""
import math

from PySide6.QtCore import Qt, QRectF, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractScrollArea

from desktop.ui.session import duration_of, end_of, source_label, trim_edge


class TimelineView(QAbstractScrollArea):
    selected = Signal(int)
    edit_started = Signal()
    edited = Signal()
    seeked = Signal(float)
    HEADER = 205
    RULER = 34
    LANE = 86
    COLORS = ("#ec985d", "#54bcb5", "#9b99db", "#dbb760", "#81bacf")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project = None
        self.waves = {}
        self.selection = -1
        self.pps = 36.
        self.playhead = 0.
        self.snap = False
        self.drag = None
        self.drag_changed = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.viewport().setMouseTracking(True)
        self.horizontalScrollBar().valueChanged.connect(self.viewport().update)
        self.verticalScrollBar().valueChanged.connect(self.viewport().update)

    @property
    def sources(self):
        return list(dict.fromkeys(c.source for c in self.project.clips)) if self.project else []

    @property
    def length(self):
        return max((end_of(c, self.waves) for c in self.project.clips), default=0.) if self.project else 0.

    def set_project(self, project, waves):
        self.project, self.waves = project, waves
        self.selection = -1
        self.refresh()

    def refresh(self):
        self.update_ranges()
        self.viewport().update()

    def update_ranges(self):
        width = max(1, self.viewport().width()-self.HEADER)
        height = max(1, self.viewport().height()-self.RULER)
        maximum = max(0, math.ceil((self.length + 4)*self.pps) - width)
        self.horizontalScrollBar().setRange(0, maximum)
        self.horizontalScrollBar().setPageStep(width)
        self.verticalScrollBar().setRange(0, max(0, len(self.sources)*self.LANE-height))
        self.verticalScrollBar().setPageStep(height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_ranges()

    def x(self, time):
        return self.HEADER + time*self.pps - self.horizontalScrollBar().value()

    def time(self, x):
        return max(0., (x-self.HEADER+self.horizontalScrollBar().value())/self.pps)

    def y(self, lane):
        return self.RULER + lane*self.LANE - self.verticalScrollBar().value()

    def zoom(self, pps):
        anchor = self.time(self.HEADER)
        self.pps = float(pps)
        self.update_ranges()
        self.horizontalScrollBar().setValue(round(anchor*self.pps))
        self.viewport().update()

    def fit(self):
        self.horizontalScrollBar().setValue(0)
        self.pps = max(1., min(250., (self.viewport().width()-self.HEADER-20)/max(1., self.length)))
        self.refresh()

    def set_playhead(self, seconds, follow=False):
        self.playhead = max(0., seconds)
        if follow and self.x(self.playhead) > self.viewport().width()-10:
            self.horizontalScrollBar().setValue(round(self.playhead*self.pps))
        self.viewport().update()

    def quantize(self, sec):
        if self.snap and self.project.bpm:
            step = 60 / self.project.bpm
            return round(sec/step)*step
        return sec

    def clip_rect(self, c):
        lane = self.sources.index(c.source)
        return QRectF(self.x(c.start), self.y(lane)+8,
                      max(1., (end_of(c, self.waves)-c.start)*self.pps), self.LANE-16)

    def paintEvent(self, event):
        painter = QPainter(self.viewport())
        w, h = self.viewport().width(), self.viewport().height()
        painter.fillRect(0, 0, w, h, QColor("#131518"))
        if not self.project:
            return
        painter.save()
        painter.setClipRect(self.HEADER, self.RULER, max(0,w-self.HEADER), max(0,h-self.RULER))
        sources = self.sources
        for i, source in enumerate(sources):
            y = self.y(i)
            if y+self.LANE < self.RULER or y > h:
                continue
            painter.fillRect(self.HEADER, y, max(0,w-self.HEADER), self.LANE,
                             QColor("#191c20" if i%2==0 else "#202327"))
            painter.setPen(QColor("#303338"))
            painter.drawLine(self.HEADER, y+self.LANE-1, w, y+self.LANE-1)
        left, right = self.time(self.HEADER), self.time(w)
        # Adaptive seconds grid and a finer beat grid only at readable zoom.
        step = next(s for s in (.25,.5,1,2,5,10,15,30,60,120,300,600,1800) if s*self.pps >= 75)
        if self.project.bpm and self.snap:
            beat = 60/self.project.bpm
            if beat*self.pps >= 7:
                painter.setPen(QColor("#30353b"))
                for n in range(math.floor(left/beat), math.ceil(right/beat)+1):
                    xx = round(self.x(n*beat))
                    painter.drawLine(xx, self.RULER, xx, h)
        painter.setPen(QColor("#3a3e44"))
        for n in range(math.floor(left/step), math.ceil(right/step)+1):
            xx = round(self.x(n*step))
            painter.drawLine(xx, self.RULER, xx, h)
        for i,c in enumerate(self.project.clips):
            rect = self.clip_rect(c)
            if rect.right() < self.HEADER or rect.left() > w or rect.bottom() < self.RULER or rect.top()>h:
                continue
            color = QColor(self.COLORS[sources.index(c.source)%len(self.COLORS)])
            audible = self.project.is_audible(c.source)
            fill = color.darker(380 if audible else 650)
            painter.fillRect(rect, fill)
            painter.setPen(QPen(color if i==self.selection else fill.lighter(160), 2 if i==self.selection else 1))
            painter.drawRect(rect)
            painter.save()
            painter.setClipRect(rect.adjusted(1,1,-1,-1), Qt.ClipOperation.IntersectClip)
            painter.setPen(color if audible else QColor("#62666a"))
            waveform = self.waves[c.source]
            center = rect.center().y()+8
            amp = (rect.height()-22)/2
            for px in range(max(self.HEADER+1, math.ceil(rect.left())), min(w, math.ceil(rect.right()))):
                source_time = c.offset+(self.time(px)-c.start)/c.stretch
                end_time = source_time+1/(self.pps*c.stretch)
                first = max(0,int(source_time/waveform.bin_seconds))
                last = max(first+1,math.ceil(end_time/waveform.bin_seconds))
                peak = max(waveform.peaks[first:last],default=0)
                painter.drawLine(px, round(center-amp*peak), px, round(center+amp*peak))
            painter.setPen(QColor("#f1f3f5"))
            label = source_label(self.project,c.source)
            painter.drawText(rect.adjusted(7,2,-7,0), Qt.AlignmentFlag.AlignTop, label)
            painter.restore()
        if not sources:
            painter.setPen(QColor("#9ca3ad"))
            painter.drawText(QRectF(self.HEADER, self.RULER,w-self.HEADER,h-self.RULER),
                             Qt.AlignmentFlag.AlignCenter,"Drop audio files here to start")
        painter.setPen(QPen(QColor("#ffffff"),1))
        painter.drawLine(round(self.x(self.playhead)),self.RULER,round(self.x(self.playhead)),h)
        painter.restore()

        # Fixed track controls and time ruler sit above scrolling content.
        painter.fillRect(0, 0, self.HEADER, h, QColor("#22252a"))
        painter.save()
        painter.setClipRect(0,self.RULER,self.HEADER,max(0,h-self.RULER))
        for i,source in enumerate(sources):
            y=self.y(i)
            if y+self.LANE < self.RULER or y>h:
                continue
            color=QColor(self.COLORS[i%len(self.COLORS)])
            painter.fillRect(0,y,4,self.LANE,color)
            painter.setPen(QColor("#e2e5e9"))
            label=painter.fontMetrics().elidedText(source_label(self.project,source),Qt.TextElideMode.ElideRight,self.HEADER-22)
            painter.drawText(12,y+23,label)
            for x,letter,on in ((12,"M",source in self.project.muted_sources),
                                (50,"S",source in self.project.solo_sources)):
                painter.fillRect(x,y+36,30,25,QColor("#bb6638" if on else "#363a40"))
                painter.setPen(QColor("#fff"))
                painter.drawText(QRectF(x,y+36,30,25), Qt.AlignmentFlag.AlignCenter, letter)
            painter.setPen(QColor("#3a3e44"))
            painter.drawLine(0,y+self.LANE-1,self.HEADER,y+self.LANE-1)
        painter.restore()
        painter.fillRect(0,0,w,self.RULER,QColor("#292c31"))
        painter.setPen(QColor("#aab1ba"))
        painter.drawText(12,22,"TRACKS")
        painter.save()
        painter.setClipRect(self.HEADER,0,max(0,w-self.HEADER),self.RULER)
        for n in range(math.floor(left/step), math.ceil(right/step)+1):
            xx=round(self.x(n*step)); seconds=n*step
            painter.setPen(QColor("#b9bec6"))
            painter.drawText(xx+5,21,f"{int(seconds//60):02d}:{seconds%60:04.1f}")
            painter.drawLine(xx,self.RULER-8,xx,self.RULER)
        painter.setPen(QPen(QColor("#ffffff"),2))
        painter.drawLine(round(self.x(self.playhead)),0,round(self.x(self.playhead)),self.RULER)
        painter.restore()

    def mousePressEvent(self,event):
        if event.button()!=Qt.MouseButton.LeftButton or not self.project:
            return
        self.setFocus()
        pos=event.position()
        x,y=pos.x(),pos.y()
        if y < self.RULER and x>=self.HEADER:
            self.drag=("seek",)
            self.seeked.emit(self.time(x))
            return
        lane=math.floor((y-self.RULER+self.verticalScrollBar().value())/self.LANE)
        sources=self.sources
        if x < self.HEADER:
            if 0<=lane<len(sources) and 36<=y-self.y(lane)<=61:
                attr = "muted_sources" if 12<=x<=42 else "solo_sources" if 50<=x<=80 else None
                if attr:
                    self.edit_started.emit()
                    values=getattr(self.project,attr); source=sources[lane]
                    values.remove(source) if source in values else values.append(source)
                    self.edited.emit()
            return
        for i in range(len(self.project.clips)-1,-1,-1):
            c=self.project.clips[i]; rect=self.clip_rect(c)
            if rect.contains(pos):
                from dataclasses import replace
                self.selection=i
                self.selected.emit(i)
                edge="move"
                if rect.width()>18:
                    if x-rect.left()<7: edge="left"
                    elif rect.right()-x<7: edge="right"
                self.drag=(edge,i,replace(c),self.time(x))
                self.drag_changed=False
                self.viewport().update()
                return
        self.selection=-1
        self.selected.emit(-1)
        self.drag=("seek",)
        self.seeked.emit(self.time(x))
        self.viewport().update()

    def mouseMoveEvent(self,event):
        if not self.drag:
            return
        kind=self.drag[0]; time=self.time(event.position().x())
        if kind=="seek":
            self.seeked.emit(time)
            return
        _,index,original,anchor=self.drag
        if kind=="move":
            from dataclasses import replace
            updated=replace(original,start=max(0.,self.quantize(original.start+time-anchor)))
        else:
            boundary = original.start if kind=="left" else end_of(original,self.waves)
            updated=trim_edge(original,self.waves[original.source],kind,self.quantize(boundary+time-anchor))
        if updated != self.project.clips[index]:
            if not self.drag_changed:
                self.edit_started.emit()
                self.drag_changed=True
            self.project.clips[index]=updated
            self.viewport().update()

    def mouseReleaseEvent(self,event):
        if self.drag and event.button()==Qt.MouseButton.LeftButton:
            if self.drag[0]!="seek" and self.drag_changed:
                self.edited.emit()
                self.selected.emit(self.selection)
            self.drag=None
            self.refresh()
