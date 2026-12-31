"""Scrollable, zoomable, editable multitrack waveform canvas."""
import math

from PySide6.QtCore import Qt, QRectF, QPointF, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPainterPath, QFont, QLinearGradient, QPolygonF
from PySide6.QtWidgets import QAbstractScrollArea, QFrame

from desktop.ui.session import duration_of, end_of, source_song, trim_edge


class TimelineView(QAbstractScrollArea):
    selected = Signal(int)
    edit_started = Signal()
    edited = Signal()
    seeked = Signal(float)
    HEADER = 208
    RULER = 42
    LANE = 110
    COLORS = ("#efa86a", "#70d5c4", "#a8a4e8", "#d6b876", "#86b8e5")
    ROLE_COLORS = {"vocals": "#efa86a", "instrumental": "#70d5c4",
                   "drums": "#a8a4e8", "bass": "#86b8e5", "other": "#d6b876"}
    MUTE = (12, 72)
    SOLO = (80, 140)
    BUTTON_Y = (47, 75)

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
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.viewport().setMouseTracking(True)
        self.viewport().setToolTip("Drag clips to move; drag their edges to trim. Click the ruler to seek.")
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
        return QRectF(self.x(c.start), self.y(lane)+9,
                      max(1., (end_of(c, self.waves)-c.start)*self.pps), self.LANE-18)

    def track_identity(self, source, lane):
        song = source_song(self.project, source)
        if song:
            role = next((name for name, path in song.stems.items() if path == source), "full mix")
            title = song.title or "Audio"
            subtitle = role.replace("_", " ").capitalize()
            color = self.ROLE_COLORS.get(role, self.COLORS[lane % len(self.COLORS)])
        else:
            from pathlib import Path
            title, subtitle = Path(source).stem, "Audio"
            color = self.COLORS[lane % len(self.COLORS)]
        return title, subtitle, QColor(color)

    def paintEvent(self, event):
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.viewport().width(), self.viewport().height()
        painter.fillRect(0, 0, w, h, QColor("#111419"))
        if not self.project:
            return
        regular = QFont(painter.font())
        regular.setPixelSize(12)
        title_font = QFont(regular)
        title_font.setPixelSize(13)
        title_font.setWeight(QFont.Weight.DemiBold)
        small = QFont(regular)
        small.setPixelSize(11)
        sources = self.sources
        selected_source = self.project.clips[self.selection].source if 0 <= self.selection < len(self.project.clips) else None
        lanes = {source: i for i, source in enumerate(sources)}
        identities = {source: self.track_identity(source, i) for i, source in enumerate(sources)}
        painter.save()
        painter.setClipRect(self.HEADER, self.RULER, max(0,w-self.HEADER), max(0,h-self.RULER))
        for i, source in enumerate(sources):
            y = self.y(i)
            if y+self.LANE < self.RULER or y > h:
                continue
            painter.fillRect(self.HEADER, y, max(0,w-self.HEADER), self.LANE,
                             QColor("#1a1f27" if source==selected_source else "#171b22" if i%2==0 else "#15191f"))
            painter.setPen(QColor("#292f39"))
            painter.drawLine(self.HEADER, y+self.LANE-1, w, y+self.LANE-1)

        left, right = self.time(self.HEADER), self.time(w)
        step = next(s for s in (.25,.5,1,2,5,10,15,30,60,120,300,600,1800) if s*self.pps >= 75)
        if self.project.bpm and self.snap:
            beat = 60/self.project.bpm
            if beat*self.pps >= 7:
                painter.setPen(QColor("#242a32"))
                for n in range(math.floor(left/beat), math.ceil(right/beat)+1):
                    xx = round(self.x(n*beat))
                    painter.drawLine(xx, self.RULER, xx, h)
        painter.setPen(QColor("#303640"))
        for n in range(math.floor(left/step), math.ceil(right/step)+1):
            xx = round(self.x(n*step))
            painter.drawLine(xx, self.RULER, xx, h)
        for i,c in enumerate(self.project.clips):
            rect = self.clip_rect(c)
            if rect.right() < self.HEADER or rect.left() > w or rect.bottom() < self.RULER or rect.top()>h:
                continue
            title, role, color = identities[c.source]
            audible = self.project.is_audible(c.source)
            selected = i == self.selection
            waveform_color = color if audible else QColor("#656f7e")
            shape = QPainterPath()
            shape.addRoundedRect(rect, 7, 7)
            gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            gradient.setColorAt(0, waveform_color.darker(320))
            gradient.setColorAt(1, waveform_color.darker(540))
            painter.fillPath(shape, gradient)
            painter.save()
            painter.setClipPath(shape, Qt.ClipOperation.IntersectClip)
            painter.setPen(QPen(waveform_color, 1))
            waveform = self.waves[c.source]
            center = rect.top()+26+(rect.height()-26)/2
            amp = (rect.height()-30)/2
            lo = max(self.HEADER+1, math.ceil(rect.left()))
            hi = min(w, math.ceil(rect.right()))
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.setPen(QPen(waveform_color, 1))
            for px in range(lo, hi, 2):
                source_time = c.offset+(self.time(px)-c.start)/c.stretch
                end_time = source_time+2/(self.pps*c.stretch)
                first = max(0,int(source_time/waveform.bin_seconds))
                last = max(first+1,math.ceil(end_time/waveform.bin_seconds))
                peak = max(waveform.peaks[first:last],default=0)
                painter.drawLine(px, round(center-amp*peak), px, round(center+amp*peak))
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(QColor("#e9edf2") if audible else QColor("#a0a7b1"))
            painter.setFont(title_font)
            label = title if role=="Full mix" else f"{title} · {role}"
            label_x = max(rect.left()+9, self.HEADER+7)
            available = max(0, min(rect.right(), w)-label_x-8)
            shown = painter.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, int(available))
            painter.drawText(QRectF(label_x,rect.top()+3,available,22), Qt.AlignmentFlag.AlignVCenter, shown)
            painter.restore()
            painter.setPen(QPen(color if selected else waveform_color.darker(230), 2 if selected else 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(shape)
            if selected and rect.width()>20:
                painter.setPen(QPen(color, 2))
                for x in (rect.left()+4, rect.right()-4):
                    painter.drawLine(QPointF(x,rect.center().y()-10), QPointF(x,rect.center().y()+10))
        marker = round(self.x(self.playhead))
        painter.setPen(QPen(QColor("#f6aa6e"), 1.5))
        painter.drawLine(marker,self.RULER,marker,h)
        painter.restore()

        # Track headers remain visible while scrolling.
        painter.fillRect(0, 0, self.HEADER, h, QColor("#171b22"))
        painter.save()
        painter.setClipRect(0,self.RULER,self.HEADER,max(0,h-self.RULER))
        for i,source in enumerate(sources):
            y=self.y(i)
            if y+self.LANE < self.RULER or y>h:
                continue
            title, role, color = identities[source]
            selected = source == selected_source
            if selected:
                painter.fillRect(0,y,self.HEADER,self.LANE,QColor("#242a34"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(0,y+10,4,self.LANE-20),2,2)
            painter.setFont(title_font)
            painter.setPen(QColor("#f0f2f5"))
            name=painter.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight,self.HEADER-25)
            painter.drawText(12,y+24,name)
            painter.setFont(small)
            painter.setPen(color)
            role_text = f"{role}   ·   {self.waves[source].duration:.1f}s"
            painter.drawText(12,y+40,role_text)
            for bounds,letter,on in ((self.MUTE,"Mute",source in self.project.muted_sources),
                                     (self.SOLO,"Solo",source in self.project.solo_sources)):
                x1,x2=bounds
                button=QRectF(x1,y+self.BUTTON_Y[0],x2-x1,self.BUTTON_Y[1]-self.BUTTON_Y[0])
                painter.setPen(QPen(QColor("#f1aa6d") if on else QColor("#353e4b"),1))
                painter.setBrush(QColor("#644027") if on else QColor("#202731"))
                painter.drawRoundedRect(button,5,5)
                painter.setPen(QColor("#ffd1ac") if on else QColor("#c7cfdb"))
                painter.drawText(button, Qt.AlignmentFlag.AlignCenter, letter)
            painter.setPen(QColor("#292f39"))
            painter.drawLine(0,y+self.LANE-1,self.HEADER,y+self.LANE-1)
        painter.restore()
        painter.fillRect(0,0,w,self.RULER,QColor("#222832"))
        painter.setFont(title_font)
        painter.setPen(QColor("#c8d0dc"))
        painter.drawText(12,25,"Tracks")
        painter.setPen(QColor("#3a424f"))
        painter.drawLine(self.HEADER-1,0,self.HEADER-1,h)
        painter.save()
        painter.setClipRect(self.HEADER,0,max(0,w-self.HEADER),self.RULER)
        painter.setFont(small)
        for n in range(math.floor(left/step), math.ceil(right/step)+1):
            xx=round(self.x(n*step)); seconds=n*step
            painter.setPen(QColor("#b6c0ce"))
            stamp = f"{int(seconds//60):02d}:{seconds%60:04.1f}" if step<1 else f"{int(seconds//60):02d}:{int(seconds%60):02d}"
            painter.drawText(xx+6,24,stamp)
            painter.setPen(QColor("#566170"))
            painter.drawLine(xx,self.RULER-7,xx,self.RULER)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#f6aa6e"))
        painter.drawPolygon(QPolygonF([QPointF(marker-6,self.RULER-11),
                                       QPointF(marker+6,self.RULER-11),QPointF(marker,self.RULER-1)]))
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
            if 0<=lane<len(sources) and y>=self.RULER:
                source=sources[lane]
                if self.BUTTON_Y[0]<=y-self.y(lane)<=self.BUTTON_Y[1]:
                    attr = ("muted_sources" if self.MUTE[0]<=x<=self.MUTE[1]
                            else "solo_sources" if self.SOLO[0]<=x<=self.SOLO[1] else None)
                    if attr:
                        self.edit_started.emit()
                        values=getattr(self.project,attr)
                        values.remove(source) if source in values else values.append(source)
                        self.edited.emit()
                        return
                # Clicking the lane name selects its first clip.
                index=next(i for i,c in enumerate(self.project.clips) if c.source==source)
                self.selection=index
                self.selected.emit(index)
                self.viewport().update()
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
            pos=event.position()
            cursor=Qt.CursorShape.ArrowCursor
            if pos.x()<self.HEADER or pos.y()<self.RULER:
                cursor=Qt.CursorShape.PointingHandCursor
            elif self.project:
                for clip in reversed(self.project.clips):
                    rect=self.clip_rect(clip)
                    if rect.contains(pos):
                        cursor=(Qt.CursorShape.SizeHorCursor if rect.width()>18 and
                                min(pos.x()-rect.left(),rect.right()-pos.x())<7 else Qt.CursorShape.OpenHandCursor)
                        break
            self.viewport().setCursor(cursor)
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
