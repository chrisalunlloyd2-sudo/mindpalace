package com.mindpalace.tailscale;

import com.mindpalace.tailscale.TailnetRoles.Scope;
import org.junit.jupiter.api.Test;

import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Pins the tag→capability mapping of the tailnet ACL layer (its contract
 * points: case-insensitivity, additive role union, and fail-closed for
 * unknown peers). Uses an explicit Scope — never Scope.defaultScope(), which
 * shells out to TailscaleCli for the owner login and would touch the network.
 */
class TailnetRolesTest {

    private static TailnetIdentity id(String login, String... tags) {
        return new TailnetIdentity(login, "device", Set.of(tags));
    }

    private static Scope scope() {
        return new Scope(Set.of("owner@example.com"),           // architect logins
            // Untagged peers must be allowlisted; an architect login that is
            // not in allowUsers is (correctly) refused, as defaultScope() adds both.
            Set.of("friend@example.com", "owner@example.com"), // allowlisted users
            Set.of("TAG:Architect", "tag:builder", "tag:voter", "tag:spectator"));
    }

    @Test
    void failClosedOnEmptyIdentityAndUnknownScope() {
        assertEquals(Set.of(), TailnetRoles.capabilities(null, scope()));
        // No login and no tags at all: no identity, no capabilities.
        assertEquals(Set.of(),
            TailnetRoles.capabilities(new TailnetIdentity("", "", Set.of()), scope()));
        assertEquals(Set.of(), TailnetRoles.capabilities(id("stranger@example.com"), null));
        assertEquals(Set.of(), TailnetRoles.capabilities(id("stranger@example.com"), scope()),
            "untagged peer not on the allowlist gets nothing");
        // Tagged but with tags outside the scope's allowTags: still nothing.
        assertEquals(Set.of(),
            TailnetRoles.capabilities(id("stranger@example.com", "tag:other"), scope()));
    }

    @Test
    void architectTagGrantsEverything() {
        Set<TailnetRoles.Capability> caps =
            TailnetRoles.capabilities(id("bot1@x.com", "tag:architect"), scope());
        assertEquals(Set.of(TailnetRoles.Capability.READ_PUBLIC,
            TailnetRoles.Capability.READ_PRIVATE, TailnetRoles.Capability.VOTE,
            TailnetRoles.Capability.BUILD, TailnetRoles.Capability.ADMIN), caps);
        assertTrue(TailnetRoles.isAuthorized(id("bot1@x.com", "tag:architect"), scope()));
    }

    @Test
    void tagsAreCaseInsensitive() {
        // Scope stores allowTags lowercased; identity keeps its own case.
        Set<TailnetRoles.Capability> upper =
            TailnetRoles.capabilities(id("bot2@x.com", "TAG:VOTER"), scope());
        assertEquals(Set.of(TailnetRoles.Capability.READ_PUBLIC, TailnetRoles.Capability.VOTE), upper);
    }

    @Test
    void rolesAreAdditiveAcrossTags() {
        // voter + spectator => union (READ_PUBLIC, VOTE); builder adds READ_PRIVATE + BUILD.
        Set<TailnetRoles.Capability> caps =
            TailnetRoles.capabilities(id("bot3@x.com", "tag:voter", "tag:spectator", "tag:builder"), scope());
        assertEquals(Set.of(TailnetRoles.Capability.READ_PUBLIC,
            TailnetRoles.Capability.VOTE, TailnetRoles.Capability.READ_PRIVATE,
            TailnetRoles.Capability.BUILD), caps);
        assertFalse(caps.contains(TailnetRoles.Capability.ADMIN),
            "union of non-architect tags must not leak ADMIN");
    }

    @Test
    void untaggedAllowlistedUserGetsReadPublicOnly() {
        // On the allowUsers list but NOT in architectLogins: read-only.
        assertEquals(Set.of(TailnetRoles.Capability.READ_PUBLIC),
            TailnetRoles.capabilities(id("friend@example.com"), scope()));
        // In architectLogins too: full grant without any tag.
        Set<TailnetRoles.Capability> owner =
            TailnetRoles.capabilities(id("OWNER@EXAMPLE.COM"), scope());
        assertTrue(owner.contains(TailnetRoles.Capability.ADMIN));
        assertEquals(5, owner.size(), "owner login gets all five capabilities");
    }
}
