# Localhost verification

The app ran at `http://127.0.0.1:61303` with local file storage and a disposable test profile.

- [Login page](01-login.png)
- [Dashboard with a dummy folder and document](02-dashboard.png)

The test checked the health endpoint, API documentation, registration, login, folder creation, upload, a five-minute download link, matching downloaded bytes, and deletion. The old link returned HTTP 404 after deletion.
