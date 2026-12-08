**Lancer le projet**<br>
cd projet_908<br>
docker compose up -d --build

**Obtenir les identifiants (NodeRED, Chirpstack)**<br>
docker compose logs nodered | grep -A 3 "Identifiant"

**Acceder aux tableaux de bord Chirpstack et NodeRED**<br>
Chirpstack: http://localhost:8080/<br>
NodeRED: http://localhost:1880/dashboard/ui

**Eteindre**<br>
docker compose down -v