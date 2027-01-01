// Exercise the real transport on a private loopback port, with no NTP service.
#include "ntp_socket.h"
#include <cassert>
#include <cstring>
#include <initializer_list>

int main() {
    const int peer = socket(AF_INET, SOCK_DGRAM, 0);
    assert(peer >= 0);
    sockaddr_in server = {};
    server.sin_family = AF_INET;
    server.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    assert(bind(peer, reinterpret_cast<sockaddr*>(&server), sizeof(server)) == 0);
    socklen_t length = sizeof(server);
    assert(getsockname(peer, reinterpret_cast<sockaddr*>(&server), &length) == 0);

    NtpSocket probe;
    const uint8_t request[48] = {0x23};
    uint8_t packet[64] = {};
    for (int size : {48, 64}) {
        assert(probe.sendRequest(server.sin_addr.s_addr, ntohs(server.sin_port), request));
        sockaddr_in client = {};
        length = sizeof(client);
        assert(recvfrom(peer, packet, sizeof(packet), 0,
                        reinterpret_cast<sockaddr*>(&client), &length) == 48);
        assert(client.sin_port && !memcmp(packet, request, sizeof(request)));
        assert(probe.receive() < 0); // Empty queue must return immediately.

        for (int bytes : {12, size}) {
            assert(sendto(peer, packet, bytes, 0,
                          reinterpret_cast<sockaddr*>(&client), length) == bytes);
            // Delivery may be asynchronous even on the loopback interface.
            int received = -1;
            for (int i = 0; i < 1000 && received < 0; ++i) {
                received = probe.receive();
                if (received < 0) usleep(1000);
            }
            assert(received == (bytes < 48 ? bytes : 48));
        }
        assert(probe.receive() < 0);
        probe.stop();
        probe.stop();
    }
    close(peer);
}
