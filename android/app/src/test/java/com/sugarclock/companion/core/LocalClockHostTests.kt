package com.sugarclock.companion.core

import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test
import java.net.Inet6Address
import java.net.InetAddress
import java.net.URL

class LocalClockHostTests {
    @Test
    fun acceptsPrivateAndLinkLocalAddressesAndMdnsOrigins() {
        val cases = mapOf(
            "  http://192.168.4.1/ " to "192.168.4.1",
            "10.0.0.1:8080" to "10.0.0.1:8080",
            "172.16.0.1" to "172.16.0.1",
            "172.31.255.254" to "172.31.255.254",
            "169.254.8.9" to "169.254.8.9",
            "HTTPS://Kitchen-2.LOCAL:8080/" to "kitchen-2.local:8080",
            "clock.home.local." to "clock.home.local",
            "fd12:3456::7" to "[fd12:3456::7]",
            "[fc00::1]" to "[fc00::1]",
            "http://[FE80::a]:65535/" to "[fe80::a]:65535",
            "febf::1" to "[febf::1]",
        )
        for ((input, expected) in cases) {
            assertEquals(input, expected, LocalClockIdentity.normalizedHost(input))
            assertEquals(expected, LocalClockIdentity.normalizedHost(expected))
            if (!expected.contains(".local")) {
                val url = URL("http://$expected/api/status")
                assertEquals(url.toString(), LocalClockIdentity.localUrl(url) { error("Unexpected DNS") }.toString())
            }
        }
    }

    @Test
    fun rejectsPublicNonLanAndAmbiguousHosts() {
        val cases = listOf(
            "", "  ", "8.8.8.8", "http://1.1.1.1:80/", "172.15.255.255", "172.32.0.1",
            "192.169.0.1", "169.255.1.2", "100.64.0.1", "0.0.0.0", "224.0.0.1", "255.255.255.255",
            "127.0.0.1", "localhost", "::1", "[::]", "ff02::1", "fec0::1", "fe7f::1", "fbff::1",
            "2606:4700:4700::1111", "http://[2001:db8::1]/", "::ffff:8.8.8.8", "::ffff:0808:0808",
            "[fe80::1%wlan0]", "[fd00::1", "fd00::1]", "[10.0.0.1]", "[abcd]",
            "10.0.0.256", "10.1", "10.0.0.01", "010.0.0.1", "0x0a000001", "167772161", "10.0.0.1.",
            "clock", "local", "clock.lan", "example.org", "https://example.org/", "clock.local.example.org",
            ".local", "clock..local", "-clock.local", "clock-.local", "bad_name.local", "clöck.local",
            "${"a".repeat(64)}.local", "${"abc.".repeat(63)}local", "192.168.0.1:0", "clock.local:65536",
            "clock.local:", "clock.local:-1", "clock.local:80:90", "clock.local:abc", "[fc00::2]:66000",
            "http://user@clock.local", "http://10.0.0.1@evil.example", "10.0.0.1/path", "clock.local#x",
            "clock.local?x", "clock.local//", "http://https://clock.local", "ftp://clock.local",
            "clock.local\\@example.org", "clock%2elocal", "bad host.local", "clock\r\n.local",
        )
        cases.forEach { assertNull(it, LocalClockIdentity.normalizedHost(it)) }
    }

    @Test
    fun malformedIpv6LiteralsAreRejectedBeforeNameResolution() {
        for (host in listOf("[fd00:::1]", "[1:2]", "[fd00:1]", "[fd00::1::2]", "[fd00::12345]")) {
            assertNull(host, LocalClockIdentity.normalizedHost(host))
            assertNull(host, LocalClockIdentity.normalizedHost("http://$host:8080/"))
            assertThrows(ClockError.Disconnected::class.java) {
                LocalClockIdentity.localUrl(URL("http", host, 8080, "/")) { error("Unexpected DNS") }
            }
        }
    }

    @Test
    fun rejectsMissingAuthorityBeforeResolution() {
        assertThrows(ClockError.Disconnected::class.java) {
            LocalClockIdentity.localUrl(URL("http:/api/status")) { error("Unexpected DNS") }
        }
    }

    @Test
    fun mdnsPrefersLanIpv4AndRejectsScopedIpv6() {
        val url = URL("http://clock.local/api/status")
        val scoped = Inet6Address.getByAddress(null, InetAddress.getByName("fe80::1").address, 3)
        val ipv4 = InetAddress.getByName("192.168.1.20")
        val ula = InetAddress.getByName("fd12:3456::7")
        val pinned = LocalClockIdentity.localUrl(url) { arrayOf(scoped, ula, ipv4) }
        assertEquals("http://192.168.1.20/api/status", pinned.toString())
        assertThrows(ClockError.Disconnected::class.java) {
            LocalClockIdentity.localUrl(url) { arrayOf(scoped) }
        }
    }

    @Test
    fun mdnsFallsBackToUnscopedIpv6Ula() {
        val url = URL("http://clock.local:8080/api/status")
        val ula = InetAddress.getByName("fd12:3456::7")
        val pinned = LocalClockIdentity.localUrl(url) { arrayOf(ula) }
        assertEquals("http://[${ula.hostAddress}]:8080/api/status", pinned.toString())
    }

    @Test
    fun pinsMdnsToALocalAddressBeforeSendingHttp() {
        val url = URL("http://clock.local:8080/api/test/tone?hz=3000")
        val public = InetAddress.getByName("8.8.8.8")
        assertThrows(ClockError.Disconnected::class.java) {
            LocalClockIdentity.localUrl(url) { arrayOf(public) }
        }
        val pinned = LocalClockIdentity.localUrl(url) { host ->
            assertEquals("clock.local", host)
            arrayOf(public, InetAddress.getByName("192.168.1.20"))
        }
        assertEquals("http://192.168.1.20:8080/api/test/tone?hz=3000", pinned.toString())
        assertThrows(ClockError.Disconnected::class.java) {
            LocalClockIdentity.localUrl(URL("http://example.org/api/status")) { error("Unexpected DNS") }
        }
    }

    @Test
    fun invalidSavedOrDiscoveredHostsNeverReachHttp() = runTest {
        var calls = 0
        val http = object : LocalHTTP {
            override suspend fun send(request: LocalHttpRequest): LocalHttpResponse {
                calls++
                return LocalHttpResponse(404, byteArrayOf())
            }
        }
        val network = LocalClockNetwork(http, http)
        assertNull(network.connect("example.org", expecting = null))
        assertNull(network.probe("8.8.8.8"))
        assertEquals(0, calls)
    }
}
