"""
Build script to create a self-contained executable for StreamDownloader.

Usage:
    python build_exe.py

This script:
1. Installs PyInstaller (if not already installed)
2. Bundles PluginDown.py with all dependencies into a single .exe
3. Handles Playwright/Chromium browser embedding
4. Creates dist/StreamDownloader/StreamDownloader.exe
"""

import os
import sys
import subprocess
import shutil
from pathlib import Path

def run_command(cmd, description):
    """Run a shell command and handle errors."""
    print(f"\n{'='*60}")
    print(f"► {description}")
    print(f"{'='*60}")
    result = subprocess.run(cmd, shell=True)
    if result.returncode != 0:
        print(f"✗ Failed: {description}")
        sys.exit(1)
    print(f"✓ Completed: {description}")

def main():
    base_dir = Path(__file__).parent
    
    print("╔════════════════════════════════════════════════════════════╗")
    print("║     StreamDownloader - Build Executable                    ║")
    print("╚════════════════════════════════════════════════════════════╝")
    
    # Step 1: Install PyInstaller
    run_command(
        f"{sys.executable} -m pip install pyinstaller",
        "Installing PyInstaller"
    )
    
    # Step 2: Install Playwright browsers
    run_command(
        f"{sys.executable} -m playwright install chromium",
        "Installing Playwright Chromium browser"
    )
    
    # Step 3: Build executable with PyInstaller
    print(f"\n{'='*60}")
    print("► Building executable with PyInstaller")
    print(f"{'='*60}")
    
    cmd = (
        f"{sys.executable} -m PyInstaller "
        f"--onedir "
        f"--windowed "
        f"--name StreamDownloader "
        f"--collect-all playwright "
        f"--collect-all PySide6 "
        f"--noconfirm "
        f"PluginDown.py"
    )
    
    result = subprocess.run(cmd, shell=True, cwd=str(base_dir))
    if result.returncode != 0:
        print("✗ Failed: Building executable with PyInstaller")
        sys.exit(1)
    print("✓ Completed: Building executable with PyInstaller")
    
    # Step 4: Copy Playwright browsers to dist folder
    print(f"\n{'='*60}")
    print("► Embedding Playwright Chromium browser")
    print(f"{'='*60}")
    
    playwright_data = Path.home() / ".playwright"
    dist_exe = base_dir / "dist" / "StreamDownloader"
    
    if playwright_data.exists():
        playwright_dest = dist_exe / ".playwright"
        if playwright_dest.exists():
            shutil.rmtree(playwright_dest)
        print(f"Copying Playwright data from {playwright_data}")
        shutil.copytree(playwright_data, playwright_dest)
        print(f"✓ Playwright embedded at {playwright_dest}")
    else:
        print(f"⚠ Warning: Playwright data not found at {playwright_data}")
        print("  Browser will be downloaded on first run.")
    
    # Step 5: Summary
    exe_path = dist_exe / "StreamDownloader.exe"
    
    print(f"\n{'='*60}")
    print("║ BUILD COMPLETE")
    print(f"{'='*60}")
    print(f"\n✓ Executable created: {exe_path}")
    print(f"\nYou can now:")
    print(f"  1. Run the executable directly:")
    print(f"     {exe_path}")
    print(f"  2. Create a shortcut to the .exe file")
    print(f"  3. Share the 'dist/StreamDownloader' folder")
    print(f"\nNote: The executable includes:")
    print(f"  - Python runtime")
    print(f"  - All dependencies (PySide6, Playwright, Requests)")
    print(f"  - Chromium browser (if embedded above)")
    print(f"\nFirst run may take longer as MicroPython initializes.")
    

if __name__ == "__main__":
    main()
