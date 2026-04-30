"""
Splash Screen for Fleet Manager Application

A minimal, production-ready splash screen that displays during application
initialization. Designed to showcase the JK Tyre logo on a matching yellow
background, making the logo appear large and seamlessly integrated.

Key Design Principles:
- Yellow (#FFE000) background matches the logo's own background exactly
- Window sized to the logo's native ~2.78:1 aspect ratio (960×380 px)
- Logo scaled to fill ~98% of the window width for maximum visual impact
- Transparent-margin trimming ensures the logo occupies all available space
- Frameless, borderless design blends with modern UI
- Content centered using QVBoxLayout with proper alignment
"""

from pathlib import Path
from PyQt5.QtWidgets import QWidget, QVBoxLayout, QLabel, QApplication
from PyQt5.QtCore import Qt, QTimer, QRect, pyqtSignal
from PyQt5.QtGui import QPixmap, QFont, QImage
from config.settings import RESOURCES_DIR


class SplashScreen(QWidget):
    """
    Production-ready splash screen with centered logo and tagline.
    
    This implementation ensures:
    - Perfect centering on the primary screen
    - Content vertically and horizontally centered
    - No layout artifacts or visual shifting
    - Minimal, professional appearance
    - Automatic close after initialization or timeout
    
    Attributes:
        finished (pyqtSignal): Emitted when splash screen should close
    """
    
    # Signal emitted when splash screen should close
    finished = pyqtSignal()
    
    # Fixed splash screen dimensions (width x height in pixels)
    SPLASH_WIDTH = 600
    SPLASH_HEIGHT = 250
    
    # Logo scaling configuration
    LOGO_TARGET_HEIGHT = 200  # Height in pixels, preserves aspect ratio
    LOGO_MAX_WIDTH_RATIO = 0.90  # Max width as a fraction of splash width
    
    # Timing configuration
    DEFAULT_MIN_DISPLAY_TIME = 2000  # Milliseconds
    
    def __init__(self, logo_path=None, tagline="Fleet Management System", 
                 min_display_time=DEFAULT_MIN_DISPLAY_TIME):
        """
        Initialize the splash screen.
        
        Args:
            logo_path (str or Path): Path to logo PNG file. If None, uses 
                                    default from resources/logo.png
            tagline (str): Text displayed below logo
            min_display_time (int): Minimum display time in milliseconds
        """
        super().__init__()
        
        # Store configuration
        self.tagline = tagline
        self.min_display_time = min_display_time
        self.logo_path = logo_path
        
        # Initialize state tracking
        self.initialization_complete = False
        self.min_time_elapsed = False
        
        # Configure window properties
        self._configure_window()
        
        # Build UI
        self._setup_ui()
        
        # Setup close timer
        self._setup_timer()
        
        # Center window AFTER size is set
        self._center_on_screen()
    
    def _configure_window(self):
        """
        Configure window flags and appearance.
        """
        self.setWindowFlags(
            Qt.FramelessWindowHint | 
            Qt.WindowStaysOnTopHint |
            Qt.SplashScreen
        )
        
        # Set fixed window size BEFORE centering
        self.setFixedSize(self.SPLASH_WIDTH, self.SPLASH_HEIGHT)
        
        # Sleek Black Background
        self.setStyleSheet("""
            SplashScreen {
                background-color: #000000;
                border: 1px solid #333333;
                margin: 0px;
                padding: 0px;
            }
        """)
    
    def _setup_ui(self):
        """
        Build the UI layout with centered content.
        
        This uses a vertical layout with proper alignment to ensure
        content is visually centered without using problematic addStretch().
        """
        # Create main layout
        # Using stretch factors ensures content is centered in available space
        layout = QVBoxLayout(self)
        
        # Add top stretch: pushes content toward vertical center
        layout.addStretch(1)
        
        # Load and display logo
        logo_label = self._create_logo_label()
        if logo_label:
            layout.addWidget(logo_label, alignment=Qt.AlignCenter)
        
        # Add spacing between logo and tagline
        layout.addSpacing(5)
        
        # Create and add tagline
        tagline_label = self._create_tagline_label()
        layout.addWidget(tagline_label, alignment=Qt.AlignCenter)
        
        # Add bottom stretch: completes vertical centering
        layout.addStretch(1)
        
        # Set layout margins to zero so logo fills the window
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        
        self.setLayout(layout)
    
    def _create_logo_label(self):
        """
        Create logo label with proportional scaling and transparency support.
        
        Returns:
            QLabel: Label containing scaled logo pixmap, or None if logo 
                   cannot be loaded.
        """
        logo_pixmap = self._load_logo_pixmap()
        if logo_pixmap is None:
            return None
        
        # Trim transparent padding so the visible logo scales as expected.
        logo_pixmap = self._trim_transparent_margins(logo_pixmap)

        # Scale logo to fit a larger target box while preserving aspect ratio.
        max_width = int(self.SPLASH_WIDTH * self.LOGO_MAX_WIDTH_RATIO)
        scaled_pixmap = logo_pixmap.scaled(
            max_width,
            self.LOGO_TARGET_HEIGHT,
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation
        )
        
        # Create label with scaled logo
        logo_label = QLabel()
        logo_label.setPixmap(scaled_pixmap)
        logo_label.setAlignment(Qt.AlignCenter)
        
        # Ensure black background so logo blends seamlessly
        logo_label.setStyleSheet("""
            QLabel {
                background-color: #000000;
                border: none;
                padding: 0px;
                margin: 0px;
            }
        """)
        
        # Keep enough vertical room for the enlarged logo.
        logo_label.setFixedHeight(self.LOGO_TARGET_HEIGHT)

        return logo_label

    def _trim_transparent_margins(self, pixmap):
        """Trim transparent borders from logo so it appears visually larger."""
        image = pixmap.toImage().convertToFormat(QImage.Format_ARGB32)
        width = image.width()
        height = image.height()

        left = width
        right = -1
        top = height
        bottom = -1

        for y in range(height):
            for x in range(width):
                if image.pixelColor(x, y).alpha() > 0:
                    if x < left:
                        left = x
                    if x > right:
                        right = x
                    if y < top:
                        top = y
                    if y > bottom:
                        bottom = y

        # No visible pixels found; return original image.
        if right < left or bottom < top:
            return pixmap

        return pixmap.copy(left, top, right - left + 1, bottom - top + 1)
    
    def _load_logo_pixmap(self):
        """
        Load logo from file with fallback to default location.
        
        Returns:
            QPixmap: Loaded logo, or None if not found or invalid.
        """
        logo_path = self.logo_path
        
        # Use default path if not provided
        if logo_path is None:
            logo_path = RESOURCES_DIR / "logo.png"
        
        logo_path = Path(logo_path)
        
        # Validate file exists
        if not logo_path.exists():
            return None
        
        # Load and validate pixmap
        pixmap = QPixmap(str(logo_path))
        if pixmap.isNull():
            return None
        
        return pixmap
    
    def _create_tagline_label(self):
        """
        Create subtitle/tagline label with subtle styling.
        
        Returns:
            QLabel: Tagline label with configured font and colors.
        """
        tagline_label = QLabel(self.tagline)
        tagline_label.setAlignment(Qt.AlignCenter)
        
        # Configure font: sans-serif, slightly smaller than default
        font = QFont("Segoe UI", 8)
        font.setWeight(QFont.Normal)
        tagline_label.setFont(font)
        
        # Style: White text on black background for contrast
        tagline_label.setStyleSheet("""
            QLabel {
                color: #FFFFFF;
                background-color: #000000;
                border: none;
                padding: 2px 0px 4px 0px;
                margin: 0px;
            }
        """)
        
        return tagline_label
    
    def _center_on_screen(self):
        """
        Center splash screen on primary screen using availableGeometry.
        
        Uses availableGeometry() instead of geometry() to avoid taskbars
        and other screen elements. This is the correct approach for
        production Qt applications.
        
        This method MUST be called AFTER setFixedSize() to ensure
        accurate positioning.
        """
        app = QApplication.instance()
        
        if app is None:
            return
        
        try:
            # Get primary screen's available geometry (excludes taskbars)
            screen_geometry = app.primaryScreen().availableGeometry()
        except AttributeError:
            # Fallback for older PyQt5 versions
            screen_geometry = app.desktop().availableGeometry(0)
        
        # Calculate center position
        # Note: screen_geometry.x() and .y() handle multi-monitor setups
        center_x = screen_geometry.x() + (screen_geometry.width() - self.SPLASH_WIDTH) // 2
        center_y = screen_geometry.y() + (screen_geometry.height() - self.SPLASH_HEIGHT) // 2
        
        # Move window to center
        self.move(center_x, center_y)
    
    def _setup_timer(self):
        """
        Setup timer for minimum display duration.
        
        This ensures the splash screen is visible for a minimum time,
        even if initialization completes quickly.
        """
        self.min_timer = QTimer()
        self.min_timer.setSingleShot(True)
        self.min_timer.timeout.connect(self._on_min_time_elapsed)
    
    def showEvent(self, event):
        """
        Handle show event - start minimum display timer.
        
        This is called when the window is about to be shown.
        We start the timer here to ensure accurate timing.
        """
        super().showEvent(event)
        self.min_timer.start(self.min_display_time)
    
    def mark_initialization_complete(self):
        """
        Mark initialization as complete.
        
        Signals that application initialization is done. The splash screen
        will close when BOTH conditions are met:
        1. Initialization is complete
        2. Minimum display time has elapsed
        
        This prevents the splash from closing too quickly if initialization
        is fast.
        """
        self.initialization_complete = True
        self._check_close_condition()
    
    def _on_min_time_elapsed(self):
        """Handle minimum display time elapsed event."""
        self.min_time_elapsed = True
        self._check_close_condition()
    
    def _check_close_condition(self):
        """
        Check if both close conditions are met.
        
        Splash screen closes when:
        1. Initialization is complete AND
        2. Minimum display time has elapsed
        
        This dual-condition approach ensures a smooth user experience
        by guaranteeing the splash is visible for an appropriate duration.
        """
        if self.initialization_complete and self.min_time_elapsed:
            # Emit finished signal and close
            self.finished.emit()
            self.close()
    
    def closeEvent(self, event):
        """
        Handle window close event.
        
        Ensures timer is stopped before closing to prevent
        memory leaks or stale timer references.
        """
        if self.min_timer.isActive():
            self.min_timer.stop()
        event.accept()
