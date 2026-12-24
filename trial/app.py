"""A Cocoa window that writes down what reaches it: python app.py NAME X Y LOG"""
import sys, time
import objc
from AppKit import (NSApplication, NSWindow, NSTextField, NSButton, NSView, NSScrollView, NSTextView, NSMakeRect, NSBackingStoreBuffered, NSColor, NSBezierPath,
                    NSMenu, NSMenuItem, NSObject, NSTimer, NSScreen)

name, X, Y, LOG = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
f = open(LOG, "a", buffering=1)
def say(*a): print(f"{time.time():.3f}", *a, file=f)

class Pad(NSView):
    def acceptsFirstMouse_(self, e): return False  # as most views
    def acceptsFirstResponder(self): return True
    @objc.python_method
    def p(self, e):
        q = self.convertPoint_fromView_(e.locationInWindow(), None)
        return f"{q.x:.0f},{q.y:.0f} n{e.clickCount()} win {e.windowNumber()}"
    def mouseDown_(self, e): say("pad down", self.p(e))
    def mouseDragged_(self, e): say("pad drag", self.p(e))
    def mouseUp_(self, e): say("pad up", self.p(e))
    def rightMouseDown_(self, e): say("pad right", self.p(e))
    def scrollWheel_(self, e): say("pad wheel", round(e.scrollingDeltaY(), 1))
    def keyDown_(self, e): say("pad key", e.characters(), e.modifierFlags() >> 16)
    def drawRect_(self, r):
        NSColor.grayColor().set(); NSBezierPath.fillRect_(r)

class Eager(Pad):
    def acceptsFirstMouse_(self, e): return True

class D(NSObject):
    def hit_(self, s): say("button pressed")
    def cut_(self, s): say("menu shortcut Cmd+K")
    def controlTextDidChange_(self, n): say("second text" if n.object() is self.second else "field text", repr(n.object().stringValue()))
    def windowDidBecomeKey_(self, n): say("window key")
    def windowDidResignKey_(self, n): say("window not key")
    def applicationDidBecomeActive_(self, n): say("app active")
    def applicationDidResignActive_(self, n): say("app not active")

app = NSApplication.sharedApplication(); app.setActivationPolicy_(0)
d = D.alloc().init(); app.setDelegate_(d)
bar, item, menu = NSMenu.alloc().init(), NSMenuItem.alloc().init(), NSMenu.alloc().initWithTitle_("Edit")
bar.addItem_(item); item.setSubmenu_(menu)
k = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Cut it", "cut:", "k"); k.setTarget_(d); menu.addItem_(k)
menu.addItem_(NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Select All", "selectAll:", "a"))
app.setMainMenu_(bar)
H = NSScreen.mainScreen().frame().size.height
w = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(NSMakeRect(X, H - Y - 300, 400, 300), 15, NSBackingStoreBuffered, False)
w.setTitle_(name); w.setDelegate_(d); c = w.contentView()
d.field = NSTextField.alloc().initWithFrame_(NSMakeRect(20, 250, 360, 24)); d.field.setDelegate_(d); c.addSubview_(d.field)
d.second = NSTextField.alloc().initWithFrame_(NSMakeRect(150, 212, 230, 24)); d.second.setDelegate_(d); c.addSubview_(d.second)
b = NSButton.alloc().initWithFrame_(NSMakeRect(20, 210, 120, 30)); b.setTitle_("Export"); b.setBezelStyle_(1); b.setTarget_(d); b.setAction_("hit:"); c.addSubview_(b)
c.addSubview_(Pad.alloc().initWithFrame_(NSMakeRect(20, 20, 170, 170)))
c.addSubview_(Eager.alloc().initWithFrame_(NSMakeRect(210, 20, 170, 170)))
w.makeKeyAndOrderFront_(None)
if name == "user": app.activateIgnoringOtherApps_(True); w.makeFirstResponder_(d.field)
say("up", w.windowNumber(), app.isActive())
app.run()
