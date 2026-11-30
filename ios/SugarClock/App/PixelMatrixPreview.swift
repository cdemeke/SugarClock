import SwiftUI

// MARK: - LED Pixel Matrix Preview (matches app-redesign-v2 led() art)

enum LEDTone {
    case on      // #6CF7A0 mint green
    case low     // #FF7A5C coral red
    case amber   // #FFB23F warm amber

    var color: Color {
        switch self {
        case .on:    return Color(red: 0.424, green: 0.969, blue: 0.627)
        case .low:   return Color(red: 1.0, green: 0.478, blue: 0.361)
        case .amber: return Color(red: 1.0, green: 0.698, blue: 0.247)
        }
    }
}

enum LEDSegment {
    case text(String, LEDTone? = nil)
    case sun
    case pet(PixelPetArtwork)
    case bar(Int, LEDTone = .on)
}

/// Crisp 32x8 (or 12x8 mini) pixel-matrix LED hardware preview matching `app-redesign-v2`.
struct PixelMatrixPreview: View {
    let segments: [LEDSegment]
    var tone: LEDTone = .on
    var columns: Int = 32
    var dim: Bool = false
    var blink: Bool = false
    var brightnessOpacity: Double = 1.0
    var cornerRadius: CGFloat = 20

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var blinkPhase: Bool = false

    init(
        text: String,
        tone: LEDTone = .on,
        columns: Int = 32,
        dim: Bool = false,
        blink: Bool = false,
        brightnessOpacity: Double = 1.0,
        cornerRadius: CGFloat = 20
    ) {
        self.segments = text.isEmpty ? [] : [.text(text, tone)]
        self.tone = tone
        self.columns = columns
        self.dim = dim
        self.blink = blink
        self.brightnessOpacity = brightnessOpacity
        self.cornerRadius = cornerRadius
    }

    init(
        segments: [LEDSegment],
        tone: LEDTone = .on,
        columns: Int = 32,
        dim: Bool = false,
        blink: Bool = false,
        brightnessOpacity: Double = 1.0,
        cornerRadius: CGFloat = 20
    ) {
        self.segments = segments
        self.tone = tone
        self.columns = columns
        self.dim = dim
        self.blink = blink
        self.brightnessOpacity = brightnessOpacity
        self.cornerRadius = cornerRadius
    }

    private static let glyphs: [Character: [String]] = [
        "0": [".##.", "#..#", "#..#", "#..#", "#..#", "#..#", ".##."],
        "1": ["..#.", ".##.", "..#.", "..#.", "..#.", "..#.", ".###"],
        "2": [".##.", "#..#", "...#", "..#.", ".#..", "#...", "####"],
        "3": ["###.", "...#", "...#", ".##.", "...#", "...#", "###."],
        "4": ["..#.", ".##.", "#.#.", "####", "..#.", "..#.", "..#."],
        "5": ["####", "#...", "###.", "...#", "...#", "#..#", ".##."],
        "6": [".##.", "#...", "#...", "###.", "#..#", "#..#", ".##."],
        "7": ["####", "...#", "..#.", "..#.", ".#..", ".#..", ".#.."],
        "8": [".##.", "#..#", "#..#", ".##.", "#..#", "#..#", ".##."],
        "9": [".##.", "#..#", "#..#", ".###", "...#", "#..#", ".##."],
        "A": [".##.", "#..#", "#..#", "####", "#..#", "#..#", "#..#"],
        "B": ["###.", "#..#", "#..#", "###.", "#..#", "#..#", "###."],
        "C": [".##.", "#..#", "#...", "#...", "#...", "#..#", ".##."],
        "D": ["###.", "#..#", "#..#", "#..#", "#..#", "#..#", "###."],
        "E": ["####", "#...", "#...", "###.", "#...", "#...", "####"],
        "F": ["####", "#...", "#...", "###.", "#...", "#...", "#..."],
        "G": [".##.", "#..#", "#...", "#.##", "#..#", "#..#", ".###"],
        "H": ["#..#", "#..#", "#..#", "####", "#..#", "#..#", "#..#"],
        "I": ["###", ".#.", ".#.", ".#.", ".#.", ".#.", "###"],
        "L": ["#...", "#...", "#...", "#...", "#...", "#...", "####"],
        "M": ["#...#", "##.##", "#.#.#", "#...#", "#...#", "#...#", "#...#"],
        "N": ["#..#", "##.#", "#.##", "#..#", "#..#", "#..#", "#..#"],
        "O": [".##.", "#..#", "#..#", "#..#", "#..#", "#..#", ".##."],
        "P": ["###.", "#..#", "#..#", "###.", "#...", "#...", "#..."],
        "R": ["###.", "#..#", "#..#", "###.", "#.#.", "#..#", "#..#"],
        "S": [".###", "#...", ".##.", "...#", "...#", "#..#", ".##."],
        "T": ["###", ".#.", ".#.", ".#.", ".#.", ".#.", ".#."],
        "U": ["#..#", "#..#", "#..#", "#..#", "#..#", "#..#", ".##."],
        "V": ["#..#", "#..#", "#..#", "#..#", "#..#", ".##.", "..#."],
        "W": ["#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"],
        "d": ["...#", "...#", ".###", "#..#", "#..#", "#..#", ".###"],
        "h": ["#...", "#...", "###.", "#..#", "#..#", "#..#", "#..#"],
        "m": [".....", ".....", "##.#.", "#.#.#", "#.#.#", "#...#", "#...#"],
        "%": ["##..", "##.#", "..#.", ".#..", "#.##", "..##", "...."],
        "!": ["#", "#", "#", "#", "#", ".", "#"],
        ":": [".", "#", ".", ".", ".", "#", "."],
        ".": [".", ".", ".", ".", ".", ".", "#"],
        "°": [".#.", "#.#", ".#.", "...", "...", "...", "..."],
        "-": ["...", "...", "...", "###", "...", "...", "..."],
        ">": [".....", "..#..", "...#.", "#####", "...#.", "..#..", "....."],
        "v": ["..#..", "..#..", "..#..", "#.#.#", ".###.", "..#..", "....."],
        " ": ["..", "..", "..", "..", "..", "..", ".."],
    ]

    private static let sunSprite = [
        "s..s..s",
        ".s.s.s.",
        "..sss..",
        "sssssss",
        "..sss..",
        ".s.s.s.",
        "s..s..s",
    ]

    private func buildColumns() -> [[Color?]] {
        var cols: [[Color?]] = []
        let gap = { cols.append(Array(repeating: nil, count: 8)) }

        for (segIndex, seg) in segments.enumerated() {
            if segIndex > 0 { gap() }
            switch seg {
            case .text(let str, let segTone):
                let colColor = (segTone ?? tone).color
                let chars = Array(str)
                for (i, ch) in chars.enumerated() {
                    let key = Self.glyphs[ch] != nil ? ch : Character(ch.uppercased())
                    guard let rows = Self.glyphs[key], let w = rows.first?.count else { continue }
                    for x in 0..<w {
                        var column: [Color?] = []
                        for y in 0..<7 {
                            let row = rows[y]
                            let idx = row.index(row.startIndex, offsetBy: x)
                            column.append(row[idx] == "#" ? colColor : nil)
                        }
                        column.append(nil)
                        cols.append(column)
                    }
                    if i < chars.count - 1 { gap() }
                }

            case .sun:
                let sunColor = Color(red: 1.0, green: 0.784, blue: 0.341)
                let rows = Self.sunSprite
                let w = rows[0].count
                for x in 0..<w {
                    var column: [Color?] = []
                    for y in 0..<rows.count {
                        let idx = rows[y].index(rows[y].startIndex, offsetBy: x)
                        column.append(rows[y][idx] == "s" ? sunColor : nil)
                    }
                    column.append(nil)
                    cols.append(column)
                }

            case .pet(let artwork):
                let pixels = artwork.pixels(frame: nil)
                var minX = 31, maxX = 0
                for y in 0..<8 {
                    for x in 0..<32 {
                        if pixels[y * 32 + x] != 0 {
                            minX = min(minX, x)
                            maxX = max(maxX, x)
                        }
                    }
                }
                if minX <= maxX {
                    for x in minX...maxX {
                        var column: [Color?] = Array(repeating: nil, count: 8)
                        for y in 0..<8 {
                            let rgb = pixels[y * 32 + x]
                            if rgb != 0 {
                                column[y] = Color(
                                    red: Double((rgb >> 16) & 255) / 255.0,
                                    green: Double((rgb >> 8) & 255) / 255.0,
                                    blue: Double(rgb & 255) / 255.0
                                )
                            }
                        }
                        cols.append(column)
                    }
                }

            case .bar(let percent, let barTone):
                let n = 14
                let filled = Int((Double(max(0, min(100, percent))) / 100.0 * Double(n)).rounded())
                let c = barTone.color
                for x in 0..<n {
                    var column: [Color?] = Array(repeating: nil, count: 8)
                    if x < filled {
                        for y in 1...5 { column[y] = c }
                    }
                    cols.append(column)
                }
            }
        }
        return cols
    }

    private var effectiveLitOpacity: Double {
        let base = dim ? 0.28 : brightnessOpacity
        if blink && blinkPhase && !reduceMotion { return base * 0.14 }
        return base
    }

    var body: some View {
        let cols = buildColumns()
        let startX = max(0, (columns - cols.count) / 2)
        let litAlpha = effectiveLitOpacity

        ZStack {
            RoundedRectangle(cornerRadius: cornerRadius)
                .fill(SugarTheme.ledBody)
                .overlay(
                    RoundedRectangle(cornerRadius: cornerRadius)
                        .strokeBorder(Color.white.opacity(0.08), lineWidth: 1.2)
                )

            Canvas { ctx, size in
                let padX = size.width * (columns <= 14 ? 0.10 : 0.068)
                let padY = size.height * 0.17
                let gridW = size.width - padX * 2
                let gridH = size.height - padY * 2
                let cellW = gridW / CGFloat(columns)
                let cellH = gridH / 8.0
                let step = min(cellW, cellH)
                let totalW = step * CGFloat(columns)
                let totalH = step * 8.0
                let originX = (size.width - totalW) / 2
                let originY = (size.height - totalH) / 2
                let pw = step * 0.76
                let ph = step * 0.76
                let offColor = Color(red: 0.122, green: 0.157, blue: 0.137)

                for y in 0..<8 {
                    for x in 0..<columns {
                        let rect = CGRect(
                            x: originX + CGFloat(x) * step + (step - pw) / 2,
                            y: originY + CGFloat(y) * step + (step - ph) / 2,
                            width: pw,
                            height: ph
                        )
                        let path = Path(roundedRect: rect, cornerRadius: max(1, pw * 0.24))
                        let srcX = x - startX
                        if srcX >= 0, srcX < cols.count, let color = cols[srcX][y] {
                            ctx.fill(path, with: .color(color.opacity(litAlpha)))
                        } else {
                            ctx.fill(path, with: .color(offColor))
                        }
                    }
                }
            }
            .shadow(color: tone.color.opacity(dim ? 0 : 0.42 * litAlpha), radius: 5)
        }
        .aspectRatio(columns <= 14 ? 1.48 : 3.05, contentMode: .fit)
        .onAppear {
            if blink && !reduceMotion {
                withAnimation(.easeInOut(duration: 0.7).repeatForever(autoreverses: true)) {
                    blinkPhase = true
                }
            }
        }
        .onChange(of: blink) { _, isBlinking in
            if isBlinking && !reduceMotion {
                withAnimation(.easeInOut(duration: 0.7).repeatForever(autoreverses: true)) {
                    blinkPhase = true
                }
            } else {
                withAnimation(.none) { blinkPhase = false }
            }
        }
    }
}

// MARK: - App-Redesign-V2 Hero Shell & Shared Controls

enum AppHeroStyle {
    case compact   // 242pt height
    case mid       // 326pt height
    case none      // Hero-less white screen (e.g. All settings)
}

enum AppHeroTone {
    case green
    case night

    var base: Color {
        self == .green ? SugarTheme.heroGreen : SugarTheme.heroNight
    }
    var sun: Color {
        self == .green ? SugarTheme.heroGreenSoft : SugarTheme.heroNightSoft
    }
}

/// Shared curved-hero screen shell matching every screen in `app-redesign-v2`.
struct AppHeroShell<HeroArt: View, TopRight: View, BodyContent: View, BottomActions: View>: View {
    @Environment(\.dismiss) private var dismiss

    let hero: AppHeroStyle
    var tone: AppHeroTone = .night
    var showBack: Bool = true
    var settingsDock: Bool = false
    var onBack: (() -> Void)? = nil
    @ViewBuilder var heroArt: HeroArt
    @ViewBuilder var topRight: TopRight
    @ViewBuilder var content: BodyContent
    @ViewBuilder var actions: BottomActions

    private var heroHeight: CGFloat {
        switch hero {
        case .compact: return 246
        case .mid:     return 332
        case .none:    return 0
        }
    }

    private var sunSize: CGFloat {
        hero == .mid ? 236 : 184
    }

    var body: some View {
        ZStack(alignment: .top) {
            SugarTheme.background.ignoresSafeArea()

            VStack(spacing: 0) {
                if hero != .none {
                    ZStack(alignment: .top) {
                        SugarHeroCurve(dip: 26)
                            .fill(tone.base)

                        // Radial soft sun circle + centered hero art
                        ZStack {
                            Circle()
                                .fill(tone.sun)
                                .frame(width: sunSize, height: sunSize)
                            heroArt
                        }
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .padding(.top, 78)
                        .padding(.bottom, 16)

                        topBar
                    }
                    .frame(height: heroHeight)
                    .frame(maxWidth: .infinity)
                    .clipped()
                } else {
                    topBar
                }

                ScrollView(showsIndicators: false) {
                    VStack(alignment: .leading, spacing: 18) {
                        content
                    }
                    .frame(maxWidth: 760, alignment: .leading)
                    .padding(.horizontal, 22)
                    .padding(.top, hero == .none ? 10 : 16)
                    .padding(.bottom, 24)
                    .frame(maxWidth: .infinity)
                }
                .scrollDismissesKeyboard(.interactively)

                actions
                    .frame(maxWidth: 760)
                    .padding(.horizontal, 22)
                    .padding(.bottom, 14)
                    .frame(maxWidth: .infinity)
                    .background(SugarTheme.background)
            }
            .ignoresSafeArea(edges: .top)
        }
        .toolbar(.hidden, for: .navigationBar)
        .toolbarColorScheme(hero == .none ? .light : .dark, for: .navigationBar)
        .foregroundStyle(SugarTheme.text)
        .tint(SugarTheme.accent)
        .modifier(ClockSettingsDock(enabled: settingsDock))
    }

    private var topBar: some View {
        HStack {
            if showBack {
                Button {
                    if let onBack { onBack() } else { dismiss() }
                } label: {
                    Image(systemName: "chevron.left")
                        .font(.system(size: 17, weight: .semibold))
                        .foregroundStyle(hero == .none ? SugarTheme.text : .white)
                        .frame(width: 40, height: 40)
                        .background(
                            hero == .none ? SugarTheme.surface : Color.white.opacity(0.16),
                            in: Circle()
                        )
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Back")
            } else {
                Color.clear.frame(width: 40, height: 40)
            }
            Spacer()
            topRight
        }
        .padding(.horizontal, 16)
        .padding(.top, 56)
    }
}

/// Crisp 92x92 white circular icon badge inside green/night heroes (Wi-Fi, Diagnostics, Help).
struct AppHeroBadge: View {
    let symbol: String
    var color: Color = SugarTheme.accent
    var size: CGFloat = 92
    var iconSize: CGFloat = 38

    var body: some View {
        ZStack {
            Circle()
                .fill(Color.white)
                .frame(width: size, height: size)
                .shadow(color: Color.black.opacity(0.22), radius: 14, x: 0, y: 8)
            Image(systemName: symbol)
                .font(.system(size: iconSize, weight: .semibold))
                .foregroundStyle(color)
        }
    }
}

/// Tappable circular frosted top-right button (`⚙` or `?`).
struct AppHeroIconButton: View {
    let symbol: String
    let label: String
    var onDark: Bool = true

    var body: some View {
        Image(systemName: symbol)
            .font(.system(size: 17, weight: .semibold))
            .foregroundStyle(onDark ? .white : SugarTheme.text)
            .frame(width: 40, height: 40)
            .background(onDark ? Color.white.opacity(0.16) : SugarTheme.surface, in: Circle())
            .accessibilityLabel(label)
    }
}

/// Rounded status pill with colored dot (`Live · updated 1 min ago`, `Not showing readings yet`, `Offline`).
struct AppStatusChip: View {
    enum Style { case green, amber, grey }
    let text: String
    var style: Style = .green

    private var fg: Color {
        switch style {
        case .green: return SugarTheme.accent
        case .amber: return Color(red: 0.788, green: 0.463, blue: 0.106)
        case .grey:  return SugarTheme.secondary
        }
    }
    private var bg: Color {
        switch style {
        case .green: return SugarTheme.accentTint
        case .amber: return SugarTheme.warningTint
        case .grey:  return SugarTheme.surface
        }
    }

    var body: some View {
        HStack(spacing: 6) {
            Circle().fill(fg).frame(width: 8, height: 8)
            Text(text)
                .font(.system(size: 14, weight: .medium))
                .foregroundStyle(fg)
                .lineLimit(1)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 6)
        .background(bg, in: Capsule())
    }
}

/// Compact white numeric stepper matching `app-redesign-v2` (Alarms, Pomodoro, System monitor, Updates).
struct AppStepper: View {
    let valueText: String
    let canDecrease: Bool
    let canIncrease: Bool
    let onDecrease: () -> Void
    let onIncrease: () -> Void

    var body: some View {
        HStack(spacing: 0) {
            Button(action: onDecrease) {
                Image(systemName: "minus")
                    .font(.system(size: 14, weight: .bold))
                    .foregroundStyle(canDecrease ? SugarTheme.accent : SugarTheme.border)
                    .frame(width: 38, height: 36)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(!canDecrease)
            .accessibilityLabel("Decrease")

            Text(valueText)
                .font(.system(size: 16, weight: .semibold).monospacedDigit())
                .foregroundStyle(SugarTheme.text)
                .frame(minWidth: 50)
                .multilineTextAlignment(.center)

            Button(action: onIncrease) {
                Image(systemName: "plus")
                    .font(.system(size: 14, weight: .bold))
                    .foregroundStyle(canIncrease ? SugarTheme.accent : SugarTheme.border)
                    .frame(width: 38, height: 36)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(!canIncrease)
            .accessibilityLabel("Increase")
        }
        .background(SugarTheme.card, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(SugarTheme.border, lineWidth: 1))
    }
}

/// Clean custom segmented pill switcher matching `.segc` in `app-redesign-v2`.
struct AppSegmentedControl<Value: Hashable>: View {
    let options: [(Value, String)]
    @Binding var selection: Value

    var body: some View {
        HStack(spacing: 3) {
            ForEach(options, id: \.0) { value, title in
                let active = selection == value
                Button {
                    withAnimation(.spring(response: 0.22, dampingFraction: 0.86)) {
                        selection = value
                    }
                } label: {
                    Text(title)
                        .font(.system(size: 14.5, weight: active ? .semibold : .medium))
                        .foregroundStyle(active ? SugarTheme.text : SugarTheme.secondary)
                        .lineLimit(1)
                        .minimumScaleFactor(0.8)
                        .frame(maxWidth: .infinity)
                        .frame(height: 36)
                        .background(
                            active ? SugarTheme.card : Color.clear,
                            in: RoundedRectangle(cornerRadius: 9)
                        )
                        .shadow(color: active ? Color.black.opacity(0.09) : .clear, radius: 3, x: 0, y: 1)
                }
                .buttonStyle(.plain)
            }
        }
        .padding(3)
        .background(SugarTheme.adaptive(0xE6ECE8, 0x222A25), in: RoundedRectangle(cornerRadius: 12))
    }
}

/// Pill chip picker matching `.chips` / `.chipb` in `app-redesign-v2` (Alarm sound, Date style, Always show).
struct AppChipPicker<Value: Hashable>: View {
    let options: [(Value, String)]
    @Binding var selection: Value

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(options, id: \.0) { value, title in
                    let active = selection == value
                    Button {
                        withAnimation(.easeOut(duration: 0.15)) { selection = value }
                    } label: {
                        Text(title)
                            .font(.system(size: 15, weight: active ? .semibold : .medium))
                            .foregroundStyle(active ? SugarTheme.accent : SugarTheme.text)
                            .padding(.horizontal, 16)
                            .frame(height: 40)
                            .background(active ? SugarTheme.accentTint : SugarTheme.surface, in: Capsule())
                            .overlay(Capsule().strokeBorder(active ? SugarTheme.accent : Color.clear, lineWidth: 2))
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(.vertical, 2)
        }
    }
}

/// Grouped container matching `.group` (`#F2F6F3`, `cornerRadius: 18`) in `app-redesign-v2`.
struct AppGroup<Content: View>: View {
    var title: String? = nil
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let title {
                Text(title)
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(SugarTheme.secondary)
                    .padding(.leading, 4)
            }
            VStack(spacing: 0) {
                content
            }
            .background(SugarTheme.surface, in: RoundedRectangle(cornerRadius: 18))
            .clipShape(RoundedRectangle(cornerRadius: 18))
        }
    }
}

/// Clean row matching `.li` in `app-redesign-v2` (`32x32` white icon tile, 17pt label, optional subtitle/value/chevron).
struct AppListRow<Trailing: View>: View {
    var symbol: String? = nil
    var sourceBrand: Int? = nil
    let title: String
    var subtitle: String? = nil
    var subtitleColor: Color = SugarTheme.secondary
    var value: String? = nil
    var valueColor: Color = SugarTheme.secondary
    var showChevron: Bool = false
    var destructive: Bool = false
    @ViewBuilder var trailing: Trailing

    init(
        symbol: String? = nil,
        sourceBrand: Int? = nil,
        title: String,
        subtitle: String? = nil,
        subtitleColor: Color = SugarTheme.secondary,
        value: String? = nil,
        valueColor: Color = SugarTheme.secondary,
        showChevron: Bool = false,
        destructive: Bool = false,
        @ViewBuilder trailing: () -> Trailing = { EmptyView() }
    ) {
        self.symbol = symbol
        self.sourceBrand = sourceBrand
        self.title = title
        self.subtitle = subtitle
        self.subtitleColor = subtitleColor
        self.value = value
        self.valueColor = valueColor
        self.showChevron = showChevron
        self.destructive = destructive
        self.trailing = trailing()
    }

    var body: some View {
        HStack(spacing: 12) {
            if let sourceBrand {
                ZStack {
                    RoundedRectangle(cornerRadius: 9)
                        .fill(SugarTheme.card)
                        .frame(width: 34, height: 34)
                    SourceBrandMark(source: sourceBrand, size: 24)
                }
            } else if let symbol {
                ZStack {
                    RoundedRectangle(cornerRadius: 9)
                        .fill(SugarTheme.card)
                        .frame(width: 34, height: 34)
                    Image(systemName: symbol)
                        .font(.system(size: 16, weight: .semibold))
                        .foregroundStyle(destructive ? Color.red : SugarTheme.accent)
                }
            }

            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.system(size: 16.5, weight: .regular))
                    .foregroundStyle(destructive ? Color.red : SugarTheme.text)
                if let subtitle, !subtitle.isEmpty {
                    Text(subtitle)
                        .font(.system(size: 13))
                        .foregroundStyle(subtitleColor)
                        .lineLimit(1)
                }
            }

            Spacer(minLength: 8)

            if let value, !value.isEmpty {
                Text(value)
                    .font(.system(size: 16))
                    .foregroundStyle(valueColor)
                    .lineLimit(1)
            }

            trailing

            if showChevron {
                Image(systemName: "chevron.right")
                    .font(.system(size: 12.5, weight: .semibold))
                    .foregroundStyle(SugarTheme.secondary.opacity(0.6))
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 11)
        .frame(minHeight: 56)
        .contentShape(Rectangle())
    }
}

/// Three-button top hardware diagram matching `.buttons-diagram` (Stopwatch & Help).
struct HardwareButtonsDiagram: View {
    var body: some View {
        HStack(spacing: 14) {
            Capsule().fill(Color(red: 0.224, green: 0.267, blue: 0.243)).frame(width: 40, height: 12)
            Capsule()
                .fill(SugarTheme.ledMint)
                .frame(width: 40, height: 12)
                .shadow(color: SugarTheme.ledMint.opacity(0.8), radius: 8)
            Capsule().fill(Color(red: 0.224, green: 0.267, blue: 0.243)).frame(width: 40, height: 12)
        }
        .padding(.horizontal, 22)
        .padding(.vertical, 14)
        .background(SugarTheme.ledBody, in: RoundedRectangle(cornerRadius: 16))
    }
}

/// Numbered green-circle step card matching `.steps li` in `app-redesign-v2`.
struct NumberedStepRow: View {
    let number: Int
    let text: String
    var body: some View {
        HStack(spacing: 14) {
            Text("\(number)")
                .font(.system(size: 14, weight: .bold))
                .foregroundStyle(.white)
                .frame(width: 28, height: 28)
                .background(SugarTheme.accent, in: Circle())
            Text(text)
                .font(.system(size: 15.5, weight: .medium))
                .foregroundStyle(SugarTheme.text)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 13)
        .background(SugarTheme.surface, in: RoundedRectangle(cornerRadius: 16))
    }
}

/// Focused native `.sheet` for replacing or removing any saved password/key (`20-password.png`).
struct SecretPasswordSheet: View {
    @Environment(\.dismiss) private var dismiss
    let title: String
    let isSaved: Bool
    var subtitle: String = "Saved on your clock. It’s never shown, even to you."
    var placeholder: String = "New password"
    var onSave: (String) -> Void
    var onRemove: (() -> Void)? = nil

    @State private var editing = false
    @State private var newValue = ""

    var body: some View {
        ScrollView(showsIndicators: false) {
            VStack(spacing: 18) {
                VStack(spacing: 8) {
                    ZStack {
                        Circle()
                            .fill(SugarTheme.accentTint)
                            .frame(width: 64, height: 64)
                        Image(systemName: "lock.fill")
                            .font(.system(size: 24, weight: .semibold))
                            .foregroundStyle(SugarTheme.accent)
                    }
                    Text(title)
                        .font(.system(size: 24, weight: .heavy, design: .rounded))
                        .multilineTextAlignment(.center)
                    Text(isSaved ? subtitle : "Saved only on your clock.")
                        .font(.system(size: 15))
                        .foregroundStyle(SugarTheme.secondary)
                        .multilineTextAlignment(.center)
                }
                .padding(.top, 14)

                if editing || !isSaved {
                    PasswordField(placeholder: placeholder, text: $newValue, elevated: false)
                    Button("Save new password") {
                        onSave(newValue)
                        dismiss()
                    }
                    .buttonStyle(SugarButtonStyle(prominent: true))
                    .disabled(newValue.isEmpty)
                } else {
                    Button("Replace password") {
                        withAnimation(.easeOut(duration: 0.2)) { editing = true }
                    }
                    .buttonStyle(SugarButtonStyle(prominent: true))
                }

                if isSaved, let onRemove {
                    Button("Remove password", role: .destructive) {
                        onRemove()
                        dismiss()
                    }
                    .buttonStyle(SugarTertiaryButtonStyle(destructive: true))
                }
            }
            .padding(.horizontal, 24)
            .padding(.top, 8)
            .padding(.bottom, 24)
        }
        .scrollDismissesKeyboard(.interactively)
        .background(SugarTheme.background.ignoresSafeArea())
        .presentationDetents([.medium, .large])
        .presentationDragIndicator(.visible)
        .presentationCornerRadius(28)
    }
}
