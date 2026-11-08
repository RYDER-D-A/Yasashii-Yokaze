# copies the server's daily database backups to this laptop
$key    = "$env:USERPROFILE\.ssh\yokaze_key.pem"
$server = "aidan@yokaze.spaincentral.cloudapp.azure.com"

New-Item -ItemType Directory -Force Backups | Out-Null
scp -i $key "${server}:~/yokaze/backups/*.db" Backups\

Write-Host "Backups downloaded"