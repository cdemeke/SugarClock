#pragma once

#include <cstdint>
#include <fcntl.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>

// The diagnostic only needs one 48-byte request and the length of one reply.
// Use the same nonblocking UDP primitives as WiFiUDP without retaining its
// 1460-byte transmit buffer or allocating another one for every receive.
class NtpSocket {
    int fd = -1;

public:
    NtpSocket() = default;
    NtpSocket(const NtpSocket&) = delete;
    NtpSocket& operator=(const NtpSocket&) = delete;
    ~NtpSocket() { stop(); }

    bool sendRequest(uint32_t address, uint16_t port, const uint8_t (&packet)[48]) {
        stop();
        fd = socket(AF_INET, SOCK_DGRAM, 0);
        if (fd < 0) return false;

        // sendto assigns an ephemeral local port, retained until stop().
        sockaddr_in peer = {};
        peer.sin_family = AF_INET;
        peer.sin_addr.s_addr = address;
        peer.sin_port = htons(port);
        if (fcntl(fd, F_SETFL, O_NONBLOCK) < 0 ||
            sendto(fd, packet, sizeof(packet), 0,
                   reinterpret_cast<const sockaddr*>(&peer), sizeof(peer)) != sizeof(packet)) {
            stop();
            return false;
        }
        return true;
    }

    int receive() {
        // A short datagram is consumed. Longer replies may have extensions.
        uint8_t reply[48];
        return recv(fd, reply, sizeof(reply), MSG_DONTWAIT);
    }

    void stop() {
        if (fd >= 0) {
            close(fd);
            fd = -1;
        }
    }
};
