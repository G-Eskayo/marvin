// MapServer.swift — HTTP server utilities for DesktopLive (#176).
// The page loads from http://127.0.0.1:8488/index.html instead of file://,
// so if the map-server goes down, the page shows a fallback frame instead of blanking.

import Foundation

let mapServerPort = 8488

// Return the HTTP URL to load the brain map from the server.
func mapServerURL(port: Int) -> URL {
    URL(string: "http://127.0.0.1:\(port)/index.html?wallpaper=1")!
}

// Return HTML to display when the map-server is down.
// This shows the same wallpaper-mode frame as the real page, with a visual cue
// that the server is unavailable.
func mapServerDownHTML() -> String {
    """
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="UTF-8">
        <title>MARVIN Brain Map</title>
        <style>
            body {
                margin: 0;
                padding: 0;
                background: #000;
                font-family: system-ui, -apple-system, sans-serif;
                color: #999;
                display: flex;
                align-items: center;
                justify-content: center;
                height: 100vh;
                overflow: hidden;
            }
            .frame {
                text-align: center;
            }
            .frame h1 {
                font-size: 24px;
                margin: 0 0 10px 0;
                font-weight: 300;
                letter-spacing: 2px;
            }
            .frame p {
                font-size: 12px;
                margin: 5px 0;
                letter-spacing: 1px;
            }
            .status {
                font-size: 14px;
                margin-top: 20px;
                opacity: 0.6;
                animation: pulse 2s infinite;
            }
            @keyframes pulse {
                0%, 100% { opacity: 0.6; }
                50% { opacity: 0.3; }
            }
        </style>
    </head>
    <body>
        <div class="frame">
            <h1>MARVIN</h1>
            <p>BRAIN MAP</p>
            <div class="status">Map server is unavailable</div>
        </div>
    </body>
    </html>
    """
}
