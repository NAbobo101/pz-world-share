"""Núcleo de domínio: regras puras, sem I/O.

Nada aqui pode tocar disco, rede ou relógio. O tempo entra como parâmetro,
os caminhos entram como valores. É isso que torna as regras testáveis em memória
— e as regras deste app decidem se um mundo de centenas de horas é sobrescrito.
"""
