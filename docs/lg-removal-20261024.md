# LG credential removal follow-up

Base: a1533b1. Branch: fix/lg-credential-removal-20261024.

Removing the last per-device credential previously regenerated the service drop-in using retained legacy credentials. With a partial legacy pair, it instead deleted the device credentials and then failed while generating the drop-in.

The helper now validates the complete per-device inventory before deletion. Removing the final device while either legacy file exists stops without changing files or restarting the service. The error directs the operator to the existing explicit `--remove` action for clearing all LG credentials. Removal of a final device without retained legacy files still works. Other device credentials remain untouched.

Seven added regression cases cover complete and partial retained legacy credentials, ordinary final-device removal, explicit removal of all credentials, an incomplete neighboring device, and an unknown target. The three legacy cases failed against the previous implementation. The test ownership stub now also works on Windows, where os.chown is absent.

Development and tests ran in a separate checkout on CP-Server. SSH to the Pi timed out twice. No production files, credentials, service state, or physical devices were changed. ARM verification and controlled deployment remain pending.

Validation: full Windows suite completed with 856 passed and one failure in the unchanged test_local_panel_session_persists_across_manager_restart. Its POSIX mode assertion expects 0600, whereas Windows reports 0666. The Linux permission assertion was preserved. All seven new removal regression cases passed. git diff --check passed.
