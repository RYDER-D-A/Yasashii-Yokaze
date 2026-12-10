# Yasashii-Yokaze
Portable Air Quality Monitor

Video: https://youtu.be/AdRAxJRTHWY

Contents
- Device: Firmware for the ESP32 (PlatformIO)
- App: As the name suggests, this is all the JavaScript, HTML & CSS for the app's styling and function
- Cloud: This is the code that sits on the server, e.g. subscriber, API, analysis, connection to outdoor data, backup code and the server configuration (in Cloud/config)
- Data: This contains all the data collected from the 7th November to 21st November
- Export: Turns a downloaded database backup into the compressed CSV files in Data
- deploy.ps1: A quick method of deploying new code to the server
- backup.ps1: A quick way to download the server's daily database backups to my laptop

Passwords and keys are not included in this repository; they are kept privately on the server.
