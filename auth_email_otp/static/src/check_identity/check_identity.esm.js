import {RPCError, rpc} from "@web/core/network/rpc";
import {CheckIdentityForm} from "@web/core/session/check_identity";
import {patch} from "@web/core/utils/patch";

patch(CheckIdentityForm.prototype, {
    setup() {
        super.setup();
        this.authMethodTemplates = {
            ...this.authMethodTemplates,
            email_otp: {
                form: "auth_email_otp.CheckIdentityFormEmailOtp",
                linkString: "auth_email_otp.CheckIdentityLinkStringEmailOtp",
            },
        };
    },
    async onSendEmailOtp() {
        this.state.error = false;
        try {
            this.state.emailOtpSent = await rpc("/web/session/identity/email_otp");
        } catch (error) {
            // Other errors, such as an expired session, get Odoo's dialog.
            if (
                !(error instanceof RPCError) ||
                error.data?.name !== "odoo.exceptions.UserError"
            ) {
                throw error;
            }
            this.state.error = error.data.message;
        }
    },
});
