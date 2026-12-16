<?xml version="1.0" encoding="UTF-8"?>
<!-- MARCXML to SRU Dublin Core (info:srw/schema/1/dc-v1.1). The
     non-approved 590 note goes to dc:source, which Silene never reads. -->
<xsl:stylesheet version="1.0"
    xmlns:xsl="http://www.w3.org/1999/XSL/Transform"
    xmlns:marc="http://www.loc.gov/MARC21/slim"
    xmlns:dc="http://purl.org/dc/elements/1.1/"
    xmlns:srw_dc="info:srw/schema/1/dc-schema"
    exclude-result-prefixes="marc">
  <xsl:output method="xml" encoding="UTF-8"/>
  <xsl:template match="/marc:record">
    <srw_dc:dc>
      <dc:identifier><xsl:value-of select="marc:controlfield[@tag='001']"/></dc:identifier>
      <xsl:for-each select="marc:datafield[@tag='245']/marc:subfield[@code='a']">
        <dc:title><xsl:value-of select="."/></dc:title>
      </xsl:for-each>
      <xsl:for-each select="marc:datafield[@tag='100' or @tag='700']/marc:subfield[@code='a']">
        <dc:creator><xsl:value-of select="."/></dc:creator>
      </xsl:for-each>
      <xsl:for-each select="marc:datafield[@tag='650']/marc:subfield[@code='a']">
        <dc:subject><xsl:value-of select="."/></dc:subject>
      </xsl:for-each>
      <xsl:for-each select="marc:datafield[@tag='260']/marc:subfield[@code='c']">
        <dc:date><xsl:value-of select="."/></dc:date>
      </xsl:for-each>
      <xsl:for-each select="marc:datafield[@tag='520']/marc:subfield[@code='a']">
        <dc:description><xsl:value-of select="."/></dc:description>
      </xsl:for-each>
      <xsl:for-each select="marc:datafield[@tag='041']/marc:subfield[@code='a']">
        <dc:language><xsl:value-of select="."/></dc:language>
      </xsl:for-each>
      <xsl:for-each select="marc:datafield[@tag='655']/marc:subfield[@code='a']">
        <dc:type><xsl:value-of select="."/></dc:type>
      </xsl:for-each>
      <xsl:for-each select="marc:datafield[@tag='540']/marc:subfield[@code='a']">
        <dc:rights><xsl:value-of select="."/></dc:rights>
      </xsl:for-each>
      <xsl:for-each select="marc:datafield[@tag='590']/marc:subfield[@code='a']">
        <dc:source><xsl:value-of select="."/></dc:source>
      </xsl:for-each>
    </srw_dc:dc>
  </xsl:template>
</xsl:stylesheet>
