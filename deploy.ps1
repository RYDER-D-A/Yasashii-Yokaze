# copies the latest app and cloud code to the server, then restarts the subscriber
$key    = "$env:USERPROFILE\.ssh\yokaze_key.pem"
$server = "aidan@yokaze.spaincentral.cloudapp.azure.com"

scp -r -i $key App "${server}:/var/www/yokaze/"
scp -i $key Cloud\subscriber.py Cloud\analysis.py Cloud\outdoor.py Cloud\backup.py Cloud\api.py "${server}:~/yokaze/"
ssh -i $key $server "sudo systemctl restart yokaze-subscriber"
ssh -i $key $server "sudo systemctl restart yokaze-subscriber yokaze-api"
Write-Host "Deployed"