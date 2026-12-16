import {describe, expect, test} from "@odoo/hoot";
import {click} from "@odoo/hoot-dom";
import {animationFrame} from "@odoo/hoot-mock";
import {makeServerError, mountWithCleanup, onRpc} from "@web/../tests/web_test_helpers";
import {CheckIdentityForm} from "@web/core/session/check_identity";
import {defineMailModels} from "@mail/../tests/mail_test_helpers";

defineMailModels();
describe.current.tags("headless");

async function mountForm(sendCode) {
    onRpc("/web/session/identity/check", () => ({
        user_id: 2,
        login: "demo",
        auth_methods: ["email_otp", "password"],
    }));
    onRpc("/web/session/identity/email_otp", sendCode);
    await mountWithCleanup(CheckIdentityForm);
    await click("button:contains(Email me a code)");
    await animationFrame();
}

test("says where the code went", async () => {
    await mountForm(() => "d***o@example.com");
    expect("p strong").toHaveText("d***o@example.com");
    expect("button:contains(Send another code)").toHaveCount(1);
    expect(".alert-danger").toHaveCount(0);
});

test("says why no code can be sent", async () => {
    await mountForm(() => {
        throw makeServerError({message: "Your account has no email address."});
    });
    expect(".alert-danger").toHaveText("Your account has no email address.");
});

test("leaves other errors to Odoo", async () => {
    expect.errors(1);
    await mountForm(() => {
        throw makeServerError({type: "AccessDenied", message: "Session expired"});
    });
    expect(".alert-danger").toHaveCount(0);
    expect.verifyErrors(["Session expired"]);
});
